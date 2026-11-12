"""
cv_screening.py — Analyse en lot des CV (100+) et sélection des meilleurs.

Le recruteur indique combien de candidats il veut retenir (ex. 5) et clique
sur UN bouton. Le système :
  1. récupère tous les CV de l'offre (texte déjà extrait à l'upload),
  2. réutilise les scores déjà calculés (sauf si "re-analyser" est coché),
  3. analyse les autres CV en parallèle avec l'IA (1 crédit "CV analysis" / CV),
  4. classe tous les candidats par score et retient les N meilleurs,
  5. (option) passe les N retenus en statut « shortlisted ».

La progression est stockée en base (table cv_screening_runs) : la page peut
être fermée/rouverte, et ça fonctionne avec plusieurs workers gunicorn.

Intégration : ce blueprint est imbriqué dans jobs_bp (voir fin de jobs_routes.py),
donc les routes sont sous /api/jobs/<job_id>/cv-screening/...
"""

import json
import logging
import threading
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from flask import Blueprint, current_app, jsonify, request, session

from models import db, User, JobOffer, JobApplication, JobApplicationFile

logger = logging.getLogger(__name__)

cv_screening_bp = Blueprint('cv_screening', __name__)

# ------------------------------------------------------------
# Réglages
# ------------------------------------------------------------
PARALLEL_WORKERS = 4          # appels IA simultanés
MAX_TOP_N = 500               # plafond du nombre de candidats sélectionnables
MAX_CV_CHARS = 6000           # caractères du CV envoyés à l'IA
STALE_AFTER_MINUTES = 10      # un run "running" sans activité est considéré mort
AI_MAX_TOKENS = 1200


# ============================================================
# MODÈLE
# ============================================================
class CvScreeningRun(db.Model):
    """Une exécution d'analyse en lot pour une offre."""
    __tablename__ = 'cv_screening_runs'
    __table_args__ = (
        db.Index('idx_cvscreen_job', 'job_offer_id'),
        {'extend_existing': True},
    )

    id = db.Column(db.Integer, primary_key=True)
    job_offer_id = db.Column(db.Integer, db.ForeignKey('job_offers.id', ondelete='CASCADE'), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)

    top_n = db.Column(db.Integer, nullable=False, default=5)
    shortlist = db.Column(db.Boolean, nullable=False, default=True)
    reanalyze = db.Column(db.Boolean, nullable=False, default=False)

    status = db.Column(db.String(20), nullable=False, default='running')  # running|completed|failed|cancelled
    total = db.Column(db.Integer, nullable=False, default=0)        # CV à traiter (analysés + réutilisés)
    processed = db.Column(db.Integer, nullable=False, default=0)
    analyzed = db.Column(db.Integer, nullable=False, default=0)     # nouvellement analysés
    reused = db.Column(db.Integer, nullable=False, default=0)       # scores déjà existants
    failed = db.Column(db.Integer, nullable=False, default=0)
    skipped_no_cv = db.Column(db.Integer, nullable=False, default=0)
    skipped_no_text = db.Column(db.Integer, nullable=False, default=0)
    credits_used = db.Column(db.Integer, nullable=False, default=0)

    results = db.Column(db.JSON, nullable=True)
    error = db.Column(db.Text, nullable=True)
    cancel_requested = db.Column(db.Boolean, nullable=False, default=False)

    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow)
    finished_at = db.Column(db.DateTime, nullable=True)

    def to_dict(self) -> Dict[str, Any]:
        total = self.total or 0
        pct = 100 if self.status == 'completed' else (
            int((self.processed or 0) * 100 / total) if total else 0
        )
        return {
            'id': self.id,
            'job_id': self.job_offer_id,
            'status': self.status,
            'top_n': self.top_n,
            'shortlist': bool(self.shortlist),
            'reanalyze': bool(self.reanalyze),
            'total': total,
            'processed': self.processed or 0,
            'progress': min(100, pct),
            'analyzed': self.analyzed or 0,
            'reused': self.reused or 0,
            'failed': self.failed or 0,
            'skipped_no_cv': self.skipped_no_cv or 0,
            'skipped_no_text': self.skipped_no_text or 0,
            'credits_used': self.credits_used or 0,
            'results': self.results,
            'error': self.error,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'finished_at': self.finished_at.isoformat() if self.finished_at else None,
        }


_table_ready = False
_table_lock = threading.Lock()


def ensure_table() -> None:
    """Crée la table au premier usage (pas besoin de toucher à app.py)."""
    global _table_ready
    if _table_ready:
        return
    with _table_lock:
        if _table_ready:
            return
        try:
            CvScreeningRun.__table__.create(bind=db.engine, checkfirst=True)
            _table_ready = True
        except Exception as e:
            logger.error(f"[CV_SCREENING] Impossible de créer la table: {e}")


# ============================================================
# COLLECTE DES CV (requêtes légères : jamais file_data)
# ============================================================
def _collect_entries(job_id: int, reanalyze: bool) -> Dict[str, Any]:
    """
    Classe chaque candidature de l'offre :
      - to_analyze : CV avec texte, pas encore de score (ou re-analyse demandée)
      - reused     : CV déjà noté (réutilisé gratuitement)
      - skipped    : sans CV / sans texte extractible
    """
    apps = db.session.query(
        JobApplication.id, JobApplication.user_id, JobApplication.status,
        JobApplication.ai_global_score,
    ).filter(JobApplication.job_offer_id == job_id).all()

    app_ids = [a.id for a in apps]
    cv_by_app: Dict[int, Any] = {}
    if app_ids:
        rows = db.session.query(
            JobApplicationFile.id, JobApplicationFile.job_application_id,
            JobApplicationFile.extracted_text, JobApplicationFile.ai_score,
            JobApplicationFile.ai_matched_skills, JobApplicationFile.ai_missing_skills,
            JobApplicationFile.ai_summary, JobApplicationFile.uploaded_at,
        ).filter(
            JobApplicationFile.job_application_id.in_(app_ids),
            JobApplicationFile.file_type == 'cv',
        ).order_by(JobApplicationFile.uploaded_at.asc()).all()
        for r in rows:  # le plus récent écrase les précédents
            cv_by_app[r.job_application_id] = r

    user_ids = list({a.user_id for a in apps})
    names: Dict[int, str] = {}
    if user_ids:
        for u in db.session.query(User.id, User.name, User.username).filter(User.id.in_(user_ids)).all():
            names[u.id] = u.name or u.username or f'Candidate {u.id}'

    to_analyze: List[Dict[str, Any]] = []
    reused: List[Dict[str, Any]] = []
    skipped_no_cv = 0
    skipped_no_text = 0

    for a in apps:
        cv = cv_by_app.get(a.id)
        if cv is None:
            skipped_no_cv += 1
            continue
        text = (cv.extracted_text or '').strip()
        if not text:
            skipped_no_text += 1
            continue

        entry = {
            'application_id': a.id,
            'user_id': a.user_id,
            'name': names.get(a.user_id, f'Candidate {a.user_id}'),
            'status': a.status,
            'cv_file_id': cv.id,
            'text': text,
        }
        existing_score = cv.ai_score if cv.ai_score is not None else a.ai_global_score
        if existing_score is not None and not reanalyze:
            entry.update({
                'score': int(existing_score),
                'matched_skills': cv.ai_matched_skills or [],
                'missing_skills': cv.ai_missing_skills or [],
                'summary': cv.ai_summary or '',
            })
            reused.append(entry)
        else:
            to_analyze.append(entry)

    return {
        'total_applicants': len(apps),
        'to_analyze': to_analyze,
        'reused': reused,
        'skipped_no_cv': skipped_no_cv,
        'skipped_no_text': skipped_no_text,
    }


# ============================================================
# ANALYSE D'UN CV (fonction pure : aucun accès DB → thread-safe)
# ============================================================
_SCREENING_SYSTEM_PROMPT = """Tu es un expert en recrutement. Tu compares UN CV à UNE offre d'emploi et tu retournes un score de correspondance en JSON strict.

FORMAT (JSON uniquement, sans texte avant/après, sans ```):
{
  "score": 78,
  "matched_skills": ["Python", "Flask"],
  "missing_skills": ["Docker"],
  "summary": "2-3 phrases en français sur l'adéquation du profil.",
  "strengths": ["..."],
  "concerns": ["..."]
}

BARÈME (sois discriminant : on classe des dizaines de CV entre eux) :
- 90-100 : correspond à presque tous les prérequis, expérience clairement pertinente
- 75-89  : très bon profil, 1-2 lacunes mineures
- 55-74  : profil partiel, lacunes notables
- 30-54  : faible correspondance
- 0-29   : hors sujet

RÈGLES :
- Base-toi UNIQUEMENT sur ce qui est écrit dans le CV (n'invente rien).
- Ignore le nom, le genre, l'âge, la nationalité, la photo : évalue seulement compétences, expérience, formation.
- "score" est un entier de 0 à 100. Listes courtes (max 5 éléments)."""


def _parse_json_object(text: str) -> Optional[Dict[str, Any]]:
    if not text:
        return None
    cleaned = text.strip()
    if cleaned.startswith('```'):
        cleaned = cleaned.strip('`')
        if cleaned.lower().startswith('json'):
            cleaned = cleaned[4:]
    start, end = cleaned.find('{'), cleaned.rfind('}')
    if start == -1 or end <= start:
        return None
    try:
        return json.loads(cleaned[start:end + 1])
    except json.JSONDecodeError:
        return None


def _score_one_cv(chat_engine, job_ctx: str, cv_text: str) -> Optional[Dict[str, Any]]:
    """Retourne {'score', 'matched_skills', ...} ou None si l'IA échoue (2 essais)."""
    messages = [
        {"role": "system", "content": _SCREENING_SYSTEM_PROMPT},
        {"role": "user", "content": f"{job_ctx}\n\n## CV DU CANDIDAT\n{cv_text[:MAX_CV_CHARS]}\n\n"
                                    f"Retourne l'évaluation en JSON strict."},
    ]
    for _ in range(2):
        try:
            raw = chat_engine._call_api(
                messages=messages, temperature=0.2,
                max_tokens=AI_MAX_TOKENS, use_system_prompt=False,
            )
        except Exception as e:
            logger.warning(f"[CV_SCREENING] Appel IA en erreur: {e}")
            continue
        data = _parse_json_object(raw)
        if not data or 'score' not in data:
            continue
        try:
            score = max(0, min(100, int(round(float(data.get('score', 0))))))
        except (TypeError, ValueError):
            continue
        return {
            'score': score,
            'matched_skills': [str(x) for x in (data.get('matched_skills') or [])][:15],
            'missing_skills': [str(x) for x in (data.get('missing_skills') or [])][:15],
            'summary': str(data.get('summary') or '')[:1500],
            'strengths': [str(x) for x in (data.get('strengths') or [])][:5],
            'concerns': [str(x) for x in (data.get('concerns') or [])][:5],
        }
    return None


def _build_job_context(job: JobOffer) -> str:
    reqs = "\n".join(f"- {r}" for r in (job.requirements or [])) or "Non spécifiés"
    resp = "\n".join(f"- {r}" for r in (job.responsibilities or [])) or "Non spécifiées"
    return (
        f"## OFFRE D'EMPLOI\n**Titre :** {job.title}\n**Entreprise :** {job.company_name}\n"
        f"**Lieu :** {job.location}\n\n### Description\n{(job.description or '')[:2000]}\n\n"
        f"### Prérequis\n{reqs}\n\n### Responsabilités\n{resp}"
    )


# ============================================================
# WORKER (thread d'arrière-plan)
# ============================================================
def _touch(run: CvScreeningRun) -> None:
    run.updated_at = datetime.utcnow()
    db.session.commit()


def _finish(run: CvScreeningRun, status: str, error: Optional[str] = None) -> None:
    run.status = status
    run.error = error
    run.finished_at = datetime.utcnow()
    run.updated_at = datetime.utcnow()
    db.session.commit()


def _screening_worker(app, run_id: int) -> None:
    with app.app_context():
        run = None
        try:
            run = CvScreeningRun.query.get(run_id)
            if not run:
                return

            job = JobOffer.query.get(run.job_offer_id)
            from handlers import get_chat_engine
            from payments_handlers import consume_cv_analysis, can_analyze_cv

            engine = get_chat_engine()
            if not job or not engine:
                _finish(run, 'failed', 'AI engine or job not available')
                return

            data = _collect_entries(job.id, run.reanalyze)
            to_analyze, reused = data['to_analyze'], data['reused']

            run.skipped_no_cv = data['skipped_no_cv']
            run.skipped_no_text = data['skipped_no_text']
            run.reused = len(reused)
            run.total = len(to_analyze) + len(reused)
            run.processed = len(reused)
            _touch(run)

            if run.total == 0:
                _finish(run, 'failed', 'No readable CV found for this job.')
                return

            job_ctx = _build_job_context(job)
            scored: List[Dict[str, Any]] = list(reused)
            quota_exhausted = False
            cancelled = False

            # ---------- Analyse parallèle ----------
            if to_analyze:
                with ThreadPoolExecutor(max_workers=PARALLEL_WORKERS) as pool:
                    futures = {
                        pool.submit(_score_one_cv, engine, job_ctx, e['text']): e
                        for e in to_analyze
                    }
                    for fut in as_completed(futures):
                        entry = futures[fut]

                        # Annulation demandée ?
                        db.session.refresh(run)
                        if run.cancel_requested and not cancelled:
                            cancelled = True
                            for f in futures:
                                f.cancel()

                        if fut.cancelled():
                            continue
                        try:
                            res = fut.result()
                        except Exception:
                            res = None

                        if res is None:
                            run.failed += 1
                            run.processed += 1
                            _touch(run)
                            continue

                        if quota_exhausted:
                            run.processed += 1
                            _touch(run)
                            continue

                        # Sauvegarde sans charger file_data (UPDATE direct)
                        now = datetime.utcnow()
                        JobApplicationFile.query.filter_by(id=entry['cv_file_id']).update({
                            'ai_score': res['score'],
                            'ai_matched_skills': res['matched_skills'],
                            'ai_missing_skills': res['missing_skills'],
                            'ai_summary': res['summary'],
                            'ai_analyzed_at': now,
                        })
                        JobApplication.query.filter_by(id=entry['application_id']).update({
                            'ai_global_score': res['score'],
                            'ai_global_summary': res['summary'],
                            'updated_at': now,
                        })

                        if consume_cv_analysis(run.user_id):
                            run.credits_used += 1
                        run.analyzed += 1
                        run.processed += 1
                        _touch(run)

                        entry.update(res)
                        scored.append(entry)

                        # Plus de crédit ? on arrête les analyses restantes
                        if not can_analyze_cv(run.user_id):
                            quota_exhausted = True
                            for f in futures:
                                f.cancel()

            # ---------- Classement + sélection ----------
            scored.sort(key=lambda e: (-e['score'], -len(e.get('matched_skills') or []), e['name'].lower()))
            top_n = max(1, min(run.top_n, MAX_TOP_N))
            top = scored[:top_n]

            marked = 0
            if run.shortlist and top and not cancelled:
                ids = [e['application_id'] for e in top]
                marked = JobApplication.query.filter(
                    JobApplication.id.in_(ids),
                    JobApplication.status.in_(['pending', 'reviewed']),
                ).update({'status': 'shortlisted', 'updated_at': datetime.utcnow()}, synchronize_session=False)
                db.session.commit()

            run.results = {
                'top': [{
                    'rank': i + 1,
                    'application_id': e['application_id'],
                    'user_id': e['user_id'],
                    'name': e['name'],
                    'score': e['score'],
                    'summary': e.get('summary', ''),
                    'matched_skills': e.get('matched_skills', []),
                    'missing_skills': e.get('missing_skills', []),
                    'strengths': e.get('strengths', []),
                    'concerns': e.get('concerns', []),
                } for i, e in enumerate(top)],
                'ranked_count': len(scored),
                'requested': top_n,
                'selected': len(top),
                'marked_shortlisted': marked,
                'cutoff_score': top[-1]['score'] if top else None,
                'quota_exhausted': quota_exhausted,
            }
            db.session.commit()

            if cancelled:
                _finish(run, 'cancelled')
            elif not scored:
                _finish(run, 'failed', 'The AI could not analyze any CV. Please try again.')
            else:
                _finish(run, 'completed')

            try:
                from notification_handlers import create_notification
                create_notification(
                    user_id=run.user_id,
                    notification_type='cv_screening_complete',
                    title=f'🏆 Top {len(top)} CV sélectionnés',
                    message=f'{len(scored)} CV classés pour « {job.title} ».',
                    link=f'/jobs/{job.id}/applicants',
                    extra_data={'job_id': job.id, 'run_id': run.id},
                )
            except Exception as ne:
                logger.warning(f"[CV_SCREENING] Notification: {ne}")

        except Exception as e:
            logger.error(f"[CV_SCREENING] ❌ Worker exception: {e}")
            traceback.print_exc()
            try:
                db.session.rollback()
                if run:
                    _finish(run, 'failed', f'Worker exception: {e}')
            except Exception:
                pass


# ============================================================
# ROUTES
# ============================================================
def _auth_job(job_id: int):
    """Retourne (user_id, job, error_response)."""
    user_id = session.get('user_id')
    if not user_id:
        return None, None, (jsonify({'success': False, 'error': 'User not authenticated',
                                     'code': 'AUTH_REQUIRED'}), 401)
    job = JobOffer.query.get(job_id)
    if not job:
        return None, None, (jsonify({'success': False, 'error': 'Job offer not found'}), 404)
    if job.user_id != user_id:
        return None, None, (jsonify({'success': False, 'error': 'Unauthorized - not the owner of this job'}), 403)
    return user_id, job, None


def _expire_stale(run: Optional[CvScreeningRun]) -> Optional[CvScreeningRun]:
    if run and run.status == 'running':
        last = run.updated_at or run.created_at
        if last and datetime.utcnow() - last > timedelta(minutes=STALE_AFTER_MINUTES):
            _finish(run, 'failed', 'Interrupted (no activity). Please start again.')
    return run


def _quota_snapshot(user_id: int) -> Dict[str, Any]:
    from payments_handlers import get_cv_analysis_quota
    q = get_cv_analysis_quota(user_id) or {}
    return {'remaining': q.get('remaining', 0), 'is_unlimited': bool(q.get('is_unlimited'))}


@cv_screening_bp.route('/<int:job_id>/cv-screening/preview', methods=['GET'])
def cv_screening_preview(job_id):
    """Chiffres affichés avant de lancer : CV trouvés, crédits nécessaires, etc."""
    user_id, job, err = _auth_job(job_id)
    if err:
        return err
    try:
        ensure_table()
        reanalyze = request.args.get('reanalyze', '0') in ('1', 'true', 'True')
        d = _collect_entries(job_id, reanalyze)
        quota = _quota_snapshot(user_id)
        return jsonify({
            'success': True,
            'total_applicants': d['total_applicants'],
            'cv_readable': len(d['to_analyze']) + len(d['reused']),
            'already_scored': len(d['reused']),
            'to_analyze': len(d['to_analyze']),
            'skipped_no_cv': d['skipped_no_cv'],
            'skipped_no_text': d['skipped_no_text'],
            'credits_needed': len(d['to_analyze']),
            'quota': quota,
        })
    except Exception as e:
        logger.error(f"[CV_SCREENING] preview: {e}")
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500


@cv_screening_bp.route('/<int:job_id>/cv-screening/start', methods=['POST'])
def cv_screening_start(job_id):
    user_id, job, err = _auth_job(job_id)
    if err:
        return err
    try:
        ensure_table()
        body = request.get_json(silent=True) or {}

        try:
            top_n = int(body.get('top_n', 5))
        except (TypeError, ValueError):
            top_n = 0
        if top_n < 1 or top_n > MAX_TOP_N:
            return jsonify({'success': False, 'code': 'INVALID_TOP_N',
                            'error': f'Choose a number between 1 and {MAX_TOP_N}.'}), 400

        reanalyze = bool(body.get('reanalyze', False))
        shortlist = bool(body.get('shortlist', True))

        # Un seul run actif par offre
        active = CvScreeningRun.query.filter_by(job_offer_id=job_id, status='running') \
            .order_by(CvScreeningRun.id.desc()).first()
        active = _expire_stale(active)
        if active and active.status == 'running':
            return jsonify({'success': False, 'code': 'ALREADY_RUNNING',
                            'error': 'An analysis is already running for this job.',
                            'run': active.to_dict()}), 409

        d = _collect_entries(job_id, reanalyze)
        readable = len(d['to_analyze']) + len(d['reused'])
        if readable == 0:
            return jsonify({'success': False, 'code': 'NO_CV',
                            'error': 'No readable CV found for this job yet.'}), 400

        needed = len(d['to_analyze'])
        quota = _quota_snapshot(user_id)
        if needed > 0 and not quota['is_unlimited'] and quota['remaining'] < needed:
            return jsonify({
                'success': False, 'code': 'INSUFFICIENT_CV_ANALYSIS_CREDITS',
                'error': (f"This needs {needed} CV analysis credits but you have {quota['remaining']}. "
                          f"Buy a pack, or keep already-scored CVs to save credits."),
                'credits_needed': needed, 'quota': quota,
            }), 402

        run = CvScreeningRun(
            job_offer_id=job_id, user_id=user_id, top_n=top_n,
            shortlist=shortlist, reanalyze=reanalyze, status='running',
            total=readable, processed=len(d['reused']),
            created_at=datetime.utcnow(), updated_at=datetime.utcnow(),
        )
        db.session.add(run)
        db.session.commit()

        app = current_app._get_current_object()
        threading.Thread(
            target=_screening_worker, args=(app, run.id),
            daemon=True, name=f'cv_screening_{run.id}',
        ).start()

        return jsonify({'success': True, 'run': run.to_dict(), 'credits_needed': needed}), 200

    except Exception as e:
        db.session.rollback()
        logger.error(f"[CV_SCREENING] start: {e}")
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500


@cv_screening_bp.route('/<int:job_id>/cv-screening/status', methods=['GET'])
def cv_screening_status(job_id):
    """Dernier run de l'offre (ou ?run_id=...)."""
    user_id, job, err = _auth_job(job_id)
    if err:
        return err
    try:
        ensure_table()
        q = CvScreeningRun.query.filter_by(job_offer_id=job_id)
        run_id = request.args.get('run_id', type=int)
        if run_id:
            q = q.filter_by(id=run_id)
        run = q.order_by(CvScreeningRun.id.desc()).first()
        run = _expire_stale(run)
        return jsonify({'success': True, 'run': run.to_dict() if run else None})
    except Exception as e:
        logger.error(f"[CV_SCREENING] status: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@cv_screening_bp.route('/<int:job_id>/cv-screening/cancel', methods=['POST'])
def cv_screening_cancel(job_id):
    user_id, job, err = _auth_job(job_id)
    if err:
        return err
    try:
        ensure_table()
        run = CvScreeningRun.query.filter_by(job_offer_id=job_id, status='running') \
            .order_by(CvScreeningRun.id.desc()).first()
        if not run:
            return jsonify({'success': False, 'error': 'No running analysis'}), 404
        run.cancel_requested = True
        db.session.commit()
        return jsonify({'success': True, 'run': run.to_dict()})
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'error': str(e)}), 500
