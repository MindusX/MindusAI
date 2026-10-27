/**
 * MINDUS FORGE — Moteur d'appel audio / vidéo (WebRTC)
 * =====================================================
 * 100 % autonome : la signalisation (offre, réponse, candidats ICE, état des
 * médias) passe par l'API de la plateforme (/api/calls/...). Aucun serveur de
 * signalisation externe. L'audio / la vidéo circulent en pair-à-pair chiffré.
 *
 * Chargé via templates/call_ui.html, qui fournit :
 *   window.MF_CALL_CONFIG = { userId, userName }
 *   window.MF_CALL_I18N   = { clé: texte traduit, ... }
 *
 * API publique :
 *   MindusCall.start(userId, 'audio'|'video', { name })   démarre un appel
 *   MindusCall.hangup()                                   raccroche / annule
 *   MindusCall.isBusy()                                   true si un appel est en cours
 *   document.addEventListener('mindus-call', e => ...)    évènements :
 *       detail.type = 'phase' | 'ended'
 */
(function () {
    'use strict';

    if (window.MindusCall) return;
    var CFG = window.MF_CALL_CONFIG || {};
    if (!CFG.userId) return;

    // ------------------------------------------------------------
    // TEXTES (le serveur injecte les traductions dans MF_CALL_I18N)
    // ------------------------------------------------------------
    var DEFAULTS = {
        incoming_video: 'Incoming video call', incoming_audio: 'Incoming voice call',
        accept: 'Accept', decline: 'Decline', audio_only: 'Answer with voice only',
        calling: 'Calling…', ringing: 'Ringing…', connecting: 'Connecting…',
        reconnecting: 'Poor connection — reconnecting…', in_call: 'In call',
        mute: 'Mute', unmute: 'Unmute', camera: 'Camera', camera_off: 'Camera off',
        share_screen: 'Share screen', stop_sharing: 'Stop sharing', flip: 'Flip',
        end_call: 'End', you: 'You',
        remote_camera_off: 'Camera is off', remote_muted: 'Microphone is off',
        call_ended: 'Call ended', call_declined: 'Call declined', no_answer: 'No answer',
        missed_call: 'Missed call', call_failed: 'Connection failed. Check your network and try again.',
        is_busy: 'is already on another call', you_busy: 'You are already in a call',
        perm_denied: 'Camera / microphone access was blocked. Allow it in your browser settings and try again.',
        no_device: 'No microphone found on this device.',
        insecure: 'Calls require a secure (HTTPS) connection.',
        no_camera_audio: 'No camera found — continuing with voice only.',
        call_unavailable: 'This call is no longer available.',
        cannot_start: 'Could not start the call.',
        network_error: 'Network error. Please try again.',
        call_with: 'Call with'
    };
    function t(key) { return (window.MF_CALL_I18N && window.MF_CALL_I18N[key]) || DEFAULTS[key] || key; }

    // ------------------------------------------------------------
    // ÉTAT
    // ------------------------------------------------------------
    var S = {
        phase: 'idle',          // idle | incoming | outgoing | connecting | active
        call: null,             // objet CallSession (to_dict)
        peer: null,             // { id, name }
        type: 'video',          // 'audio' | 'video' (type effectif)
        pc: null,
        local: null,            // MediaStream local
        remote: null,           // MediaStream distant
        sinceId: 0,
        pollTimer: null,
        pollErrors: 0,
        incomingTimer: null,
        incomingWatch: null,
        idleBusy: false,
        pendingCandidates: [],
        outCandidates: [],
        flushTimer: null,
        sendChain: Promise.resolve(),
        signalChain: Promise.resolve(),
        remoteMedia: { audio: true, video: true },
        micOn: true, camOn: true,
        sharing: false, camTrack: null, screenTrack: null,
        facing: 'user',
        startedAt: 0, timerInterval: null,
        connectTimeout: null, disconnectTimeout: null,
        statsTimer: null, lastStats: null,
        wakeLock: null, lockTimer: null,
        iceConfig: null,
        iceConfigAt: 0,
        iceRestarts: 0,
        restarting: false,
        lowBandwidth: false,
        finishing: false
    };

    var els = {};
    var tone = { ctx: null, timer: null, kind: null };
    var titleFlash = { timer: null, original: document.title };

    // ------------------------------------------------------------
    // ICÔNES (SVG inline, aucune dépendance externe)
    // ------------------------------------------------------------
    var ICON = {
        phone: '<path d="M22 16.92v3a2 2 0 0 1-2.18 2 19.79 19.79 0 0 1-8.63-3.07 19.5 19.5 0 0 1-6-6 19.79 19.79 0 0 1-3.07-8.67A2 2 0 0 1 4.11 2h3a2 2 0 0 1 2 1.72 12.84 12.84 0 0 0 .7 2.81 2 2 0 0 1-.45 2.11L8.09 9.91a16 16 0 0 0 6 6l1.27-1.27a2 2 0 0 1 2.11-.45 12.84 12.84 0 0 0 2.81.7A2 2 0 0 1 22 16.92z"/>',
        video: '<path d="m22 8-6 4 6 4V8Z"/><rect x="2" y="6" width="14" height="12" rx="2"/>',
        videoOff: '<path d="M10.66 6H14a2 2 0 0 1 2 2v2.5l5.248-3.062A.5.5 0 0 1 22 7.87v8.196"/><path d="M16 16a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h2"/><path d="m2 2 20 20"/>',
        mic: '<path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z"/><path d="M19 10v2a7 7 0 0 1-14 0v-2"/><line x1="12" x2="12" y1="19" y2="22"/>',
        micOff: '<line x1="2" x2="22" y1="2" y2="22"/><path d="M18.89 13.23A7.12 7.12 0 0 0 19 12v-2"/><path d="M5 10v2a7 7 0 0 0 12 5"/><path d="M15 9.34V5a3 3 0 0 0-5.68-1.33"/><path d="M9 9v3a3 3 0 0 0 5.12 2.12"/><line x1="12" x2="12" y1="19" y2="22"/>',
        screen: '<path d="m9 10 3-3 3 3"/><path d="M12 13V7"/><rect x="2" y="3" width="20" height="14" rx="2"/><path d="M8 21h8"/><path d="M12 17v4"/>',
        flip: '<path d="M3 12a9 9 0 0 1 9-9 9.75 9.75 0 0 1 6.74 2.74L21 8"/><path d="M21 3v5h-5"/><path d="M21 12a9 9 0 0 1-9 9 9.75 9.75 0 0 1-6.74-2.74L3 16"/><path d="M8 16H3v5"/>'
    };
    function svg(name) { return '<svg viewBox="0 0 24 24" aria-hidden="true">' + ICON[name] + '</svg>'; }

    // ------------------------------------------------------------
    // UTILITAIRES
    // ------------------------------------------------------------
    function esc(s) {
        return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
            return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
        });
    }
    function initials(name) {
        var p = String(name || '?').trim().split(/\s+/);
        return ((p[0] || '?').charAt(0) + (p.length > 1 ? p[p.length - 1].charAt(0) : '')).toUpperCase();
    }
    function fmtDuration(sec) {
        sec = Math.max(0, Math.floor(sec));
        var h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
        var mm = (m < 10 ? '0' : '') + m, ss = (s < 10 ? '0' : '') + s;
        return h > 0 ? h + ':' + mm + ':' + ss : mm + ':' + ss;
    }
    function emit(detail) {
        try { document.dispatchEvent(new CustomEvent('mindus-call', { detail: detail })); } catch (e) { /* ignore */ }
    }
    function avatarHtml(userId, name, cls) {
        return '<div class="mfc-avatar ' + (cls || '') + '"><span>' + esc(initials(name)) + '</span>' +
            (userId ? '<img src="/api/profile/avatar/' + encodeURIComponent(userId) + '" alt="" onerror="this.remove()">' : '') +
            '</div>';
    }

    // ------------------------------------------------------------
    // API HTTP
    // ------------------------------------------------------------
    function api(path, opts) {
        opts = opts || {};
        var init = {
            method: opts.method || 'GET',
            credentials: 'same-origin',
            headers: { 'Content-Type': 'application/json' },
            keepalive: !!opts.keepalive
        };
        if (opts.body !== undefined) init.body = JSON.stringify(opts.body);
        return fetch('/api/calls' + path, init).then(function (res) {
            return res.json().catch(function () { return null; }).then(function (data) {
                if (!res.ok || !data || data.success === false) {
                    var err = new Error((data && data.error) || ('HTTP ' + res.status));
                    err.status = res.status;
                    err.code = data && data.code;
                    throw err;
                }
                return data;
            });
        });
    }

    // ------------------------------------------------------------
    // INTERFACE
    // ------------------------------------------------------------
    function buildUI() {
        if (els.root) return;
        var root = document.createElement('div');
        root.className = 'mfc';
        root.setAttribute('data-mode', 'idle');
        root.setAttribute('role', 'dialog');
        root.setAttribute('aria-modal', 'true');
        root.innerHTML =
            '<div class="mfc-incoming">' +
                '<div class="mfc-incoming-card">' +
                    '<div class="mfc-avatar-wrap mfc-pulse" id="mfcInAvatar"></div>' +
                    '<div class="mfc-incoming-label" id="mfcInLabel"></div>' +
                    '<div class="mfc-incoming-name" id="mfcInName"></div>' +
                    '<div class="mfc-incoming-actions">' +
                        '<button type="button" class="mfc-btn mfc-hangup" id="mfcDecline"><span class="mfc-btn-circle">' + svg('phone') + '</span><span class="mfc-btn-label">' + esc(t('decline')) + '</span></button>' +
                        '<button type="button" class="mfc-btn mfc-accept" id="mfcAccept"><span class="mfc-btn-circle">' + svg('phone') + '</span><span class="mfc-btn-label">' + esc(t('accept')) + '</span></button>' +
                    '</div>' +
                    '<div class="mfc-incoming-extra"><button type="button" class="mfc-link-btn" id="mfcAudioOnly">' + esc(t('audio_only')) + '</button></div>' +
                '</div>' +
            '</div>' +
            '<div class="mfc-call">' +
                '<div class="mfc-stage">' +
                    '<video class="mfc-remote is-hidden" id="mfcRemote" autoplay playsinline></video>' +
                    '<div class="mfc-placeholder" id="mfcPlaceholder">' +
                        '<div class="mfc-avatar-wrap" id="mfcPhAvatar"></div>' +
                        '<div class="mfc-placeholder-name" id="mfcPhName"></div>' +
                        '<div class="mfc-placeholder-sub" id="mfcPhSub"></div>' +
                    '</div>' +
                    '<div class="mfc-top">' +
                        '<div><div class="mfc-top-name" id="mfcTopName"></div>' +
                        '<div class="mfc-top-status"><span class="mfc-dot" id="mfcDot"></span><span id="mfcStatus"></span></div></div>' +
                        '<div class="mfc-quality" id="mfcQuality" data-q="" aria-hidden="true"><i></i><i></i><i></i></div>' +
                    '</div>' +
                    '<div class="mfc-banner" id="mfcBanner"></div>' +
                    '<div class="mfc-local is-hidden" id="mfcLocal"><video id="mfcLocalVideo" autoplay playsinline muted></video><div class="mfc-local-off">' + svg('videoOff') + '</div></div>' +
                '</div>' +
                '<div class="mfc-controls">' +
                    '<button type="button" class="mfc-btn" id="mfcMic"><span class="mfc-btn-circle">' + svg('mic') + '</span><span class="mfc-btn-label">' + esc(t('mute')) + '</span></button>' +
                    '<button type="button" class="mfc-btn" id="mfcCam" hidden><span class="mfc-btn-circle">' + svg('video') + '</span><span class="mfc-btn-label">' + esc(t('camera')) + '</span></button>' +
                    '<button type="button" class="mfc-btn" id="mfcFlip" hidden><span class="mfc-btn-circle">' + svg('flip') + '</span><span class="mfc-btn-label">' + esc(t('flip')) + '</span></button>' +
                    '<button type="button" class="mfc-btn" id="mfcShare" hidden><span class="mfc-btn-circle">' + svg('screen') + '</span><span class="mfc-btn-label">' + esc(t('share_screen')) + '</span></button>' +
                    '<button type="button" class="mfc-btn mfc-hangup" id="mfcHangup"><span class="mfc-btn-circle">' + svg('phone') + '</span><span class="mfc-btn-label">' + esc(t('end_call')) + '</span></button>' +
                '</div>' +
            '</div>';
        document.body.appendChild(root);

        var toasts = document.createElement('div');
        toasts.className = 'mfc-toasts';
        toasts.setAttribute('aria-live', 'polite');
        document.body.appendChild(toasts);

        els = {
            root: root, toasts: toasts,
            inAvatar: root.querySelector('#mfcInAvatar'), inLabel: root.querySelector('#mfcInLabel'),
            inName: root.querySelector('#mfcInName'), accept: root.querySelector('#mfcAccept'),
            decline: root.querySelector('#mfcDecline'), audioOnly: root.querySelector('#mfcAudioOnly'),
            remote: root.querySelector('#mfcRemote'), placeholder: root.querySelector('#mfcPlaceholder'),
            phAvatar: root.querySelector('#mfcPhAvatar'), phName: root.querySelector('#mfcPhName'),
            phSub: root.querySelector('#mfcPhSub'), topName: root.querySelector('#mfcTopName'),
            dot: root.querySelector('#mfcDot'), status: root.querySelector('#mfcStatus'),
            quality: root.querySelector('#mfcQuality'), banner: root.querySelector('#mfcBanner'),
            local: root.querySelector('#mfcLocal'), localVideo: root.querySelector('#mfcLocalVideo'),
            mic: root.querySelector('#mfcMic'), cam: root.querySelector('#mfcCam'),
            flip: root.querySelector('#mfcFlip'), share: root.querySelector('#mfcShare'),
            hangup: root.querySelector('#mfcHangup')
        };

        els.accept.addEventListener('click', function () { acceptIncoming(false); });
        els.audioOnly.addEventListener('click', function () { acceptIncoming(true); });
        els.decline.addEventListener('click', declineIncoming);
        els.hangup.addEventListener('click', hangup);
        els.mic.addEventListener('click', toggleMic);
        els.cam.addEventListener('click', toggleCam);
        els.flip.addEventListener('click', flipCamera);
        els.share.addEventListener('click', toggleScreen);

        document.addEventListener('keydown', function (e) {
            if (S.phase === 'idle') return;
            if (e.key === 'Escape' && S.phase !== 'incoming') hangup();
            if ((e.key === 'm' || e.key === 'M') && S.phase === 'active' && !e.ctrlKey && !e.metaKey &&
                !/input|textarea/i.test((document.activeElement || {}).tagName || '')) toggleMic();
        });
    }

    function setMode(mode) { if (els.root) els.root.setAttribute('data-mode', mode); }

    function toast(message, kind) {
        if (!els.toasts) return;
        var el = document.createElement('div');
        el.className = 'mfc-toast' + (kind ? ' ' + kind : '');
        el.textContent = message;
        els.toasts.appendChild(el);
        setTimeout(function () { if (el.parentNode) el.parentNode.removeChild(el); }, 4500);
    }

    function setPhase(phase) {
        S.phase = phase;
        emit({ type: 'phase', phase: phase, peer: S.peer, callType: S.type });
    }

    function setStatus(text, dotClass) {
        if (els.status) els.status.textContent = text;
        if (els.dot) els.dot.className = 'mfc-dot' + (dotClass ? ' ' + dotClass : '');
        if (els.phSub && !S.remoteVideoVisible) els.phSub.textContent = text;
    }

    function showCallScreen() {
        var name = (S.peer && S.peer.name) || '';
        els.topName.textContent = name;
        els.phName.textContent = name;
        els.phAvatar.innerHTML = avatarHtml(S.peer && S.peer.id, name, '');
        els.phAvatar.className = 'mfc-avatar-wrap' + (S.phase === 'outgoing' ? ' mfc-pulse' : '');
        els.quality.setAttribute('data-q', '');
        var hasCam = !!(S.local && S.local.getVideoTracks().length);
        els.cam.hidden = !hasCam;
        els.share.hidden = !(hasCam && navigator.mediaDevices && navigator.mediaDevices.getDisplayMedia);
        els.flip.hidden = true;
        if (hasCam && navigator.mediaDevices && navigator.mediaDevices.enumerateDevices) {
            navigator.mediaDevices.enumerateDevices().then(function (list) {
                var cams = list.filter(function (d) { return d.kind === 'videoinput'; });
                els.flip.hidden = !(cams.length > 1 && /Android|iPhone|iPad|Mobile/i.test(navigator.userAgent));
            }).catch(function () { /* ignore */ });
        }
        els.local.classList.toggle('is-hidden', !hasCam);
        els.localVideo.srcObject = S.local || null;
        S.remoteVideoVisible = false;
        els.remote.classList.add('is-hidden');
        els.placeholder.classList.remove('is-hidden');
        refreshControls();
        setMode('call');
    }

    function refreshControls() {
        var micOn = S.micOn;
        els.mic.classList.toggle('is-off', !micOn);
        els.mic.querySelector('.mfc-btn-circle').innerHTML = svg(micOn ? 'mic' : 'micOff');
        els.mic.querySelector('.mfc-btn-label').textContent = micOn ? t('mute') : t('unmute');

        var camOn = S.camOn;
        els.cam.classList.toggle('is-off', !camOn);
        els.cam.querySelector('.mfc-btn-circle').innerHTML = svg(camOn ? 'video' : 'videoOff');
        els.cam.querySelector('.mfc-btn-label').textContent = camOn ? t('camera') : t('camera_off');
        els.local.classList.toggle('cam-off', !camOn && !S.sharing);

        els.share.classList.toggle('is-on', S.sharing);
        els.share.querySelector('.mfc-btn-label').textContent = S.sharing ? t('stop_sharing') : t('share_screen');
    }

    function updateRemoteView() {
        var hasVideoTrack = !!(S.remote && S.remote.getVideoTracks().some(function (tr) { return tr.readyState === 'live'; }));
        var show = S.type === 'video' && hasVideoTrack && S.remoteMedia.video !== false && S.phase === 'active';
        S.remoteVideoVisible = show;
        els.remote.classList.toggle('is-hidden', !show);
        els.placeholder.classList.toggle('is-hidden', show);
        if (!show && S.phase === 'active') {
            var sub = [];
            if (S.type === 'video' && S.remoteMedia.video === false) sub.push(t('remote_camera_off'));
            if (S.remoteMedia.audio === false) sub.push(t('remote_muted'));
            els.phSub.textContent = sub.length ? sub.join(' · ') : t('in_call');
        }
    }

    function showBanner(text) {
        els.banner.textContent = text || '';
        els.banner.classList.toggle('show', !!text);
    }

    // ------------------------------------------------------------
    // SONNERIES (WebAudio — aucun fichier audio externe)
    // ------------------------------------------------------------
    function burst(freqs, seconds, volume) {
        if (!tone.ctx) return;
        var ctx = tone.ctx, now = ctx.currentTime;
        var gain = ctx.createGain();
        gain.gain.setValueAtTime(0.0001, now);
        gain.gain.exponentialRampToValueAtTime(volume, now + 0.03);
        gain.gain.setValueAtTime(volume, now + seconds - 0.05);
        gain.gain.exponentialRampToValueAtTime(0.0001, now + seconds);
        gain.connect(ctx.destination);
        freqs.forEach(function (f) {
            var osc = ctx.createOscillator();
            osc.type = 'sine';
            osc.frequency.value = f;
            osc.connect(gain);
            osc.start(now);
            osc.stop(now + seconds + 0.02);
        });
    }
    function startTone(kind) {
        stopTone();
        try {
            var AC = window.AudioContext || window.webkitAudioContext;
            if (!AC) return;
            tone.ctx = tone.ctx || new AC();
            if (tone.ctx.state === 'suspended') tone.ctx.resume().catch(function () { /* bloqué sans geste */ });
            tone.kind = kind;
            var play = function () {
                if (kind === 'in') {
                    burst([440, 554], 0.35, 0.18);
                    setTimeout(function () { if (tone.kind === 'in') burst([440, 554], 0.35, 0.18); }, 500);
                    if (navigator.vibrate) navigator.vibrate([300, 150, 300]);
                } else {
                    burst([425], 1.0, 0.07);
                }
            };
            play();
            tone.timer = setInterval(play, kind === 'in' ? 2600 : 4000);
        } catch (e) { /* ignore */ }
    }
    function stopTone() {
        if (tone.timer) { clearInterval(tone.timer); tone.timer = null; }
        tone.kind = null;
        if (navigator.vibrate) { try { navigator.vibrate(0); } catch (e) { /* ignore */ } }
    }
    function playEndTone() {
        try {
            var AC = window.AudioContext || window.webkitAudioContext;
            if (!AC) return;
            tone.ctx = tone.ctx || new AC();
            if (tone.ctx.state === 'suspended') return;
            burst([480], 0.18, 0.1);
        } catch (e) { /* ignore */ }
    }

    function flashTitle(text) {
        stopTitleFlash();
        titleFlash.original = document.title;
        var on = false;
        titleFlash.timer = setInterval(function () {
            on = !on;
            document.title = on ? text : titleFlash.original;
        }, 1000);
    }
    function stopTitleFlash() {
        if (titleFlash.timer) { clearInterval(titleFlash.timer); titleFlash.timer = null; document.title = titleFlash.original; }
    }

    // ------------------------------------------------------------
    // MÉDIAS LOCAUX
    // ------------------------------------------------------------
    function getMedia(wantVideo) {
        if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
            var e = new Error('insecure'); e.name = 'InsecureContext'; return Promise.reject(e);
        }
        var audio = { echoCancellation: true, noiseSuppression: true, autoGainControl: true };
        var video = wantVideo ? { width: { ideal: 1280 }, height: { ideal: 720 }, frameRate: { ideal: 30 }, facingMode: 'user' } : false;
        return navigator.mediaDevices.getUserMedia({ audio: audio, video: video }).then(function (stream) {
            return { stream: stream, hasVideo: wantVideo, downgraded: false };
        }).catch(function (err) {
            if (wantVideo && (err.name === 'NotFoundError' || err.name === 'DevicesNotFoundError' ||
                err.name === 'OverconstrainedError' || err.name === 'NotReadableError')) {
                return navigator.mediaDevices.getUserMedia({ audio: audio, video: false }).then(function (stream) {
                    return { stream: stream, hasVideo: false, downgraded: true };
                });
            }
            throw err;
        });
    }

    function mediaErrorMessage(err) {
        var n = err && err.name;
        if (n === 'InsecureContext') return t('insecure');
        if (n === 'NotAllowedError' || n === 'SecurityError' || n === 'PermissionDeniedError') return t('perm_denied');
        if (n === 'NotFoundError' || n === 'DevicesNotFoundError') return t('no_device');
        return t('cannot_start');
    }

    function releaseMedia() {
        [S.local, S.remote].forEach(function (stream) {
            if (stream) stream.getTracks().forEach(function (tr) { try { tr.stop(); } catch (e) { /* ignore */ } });
        });
        if (S.screenTrack) { try { S.screenTrack.stop(); } catch (e) { /* ignore */ } }
        S.local = null; S.remote = null; S.screenTrack = null; S.camTrack = null; S.sharing = false;
        if (els.remote) els.remote.srcObject = null;
        if (els.localVideo) els.localVideo.srcObject = null;
    }

    // ------------------------------------------------------------
    // WEBRTC
    // ------------------------------------------------------------
    // Les identifiants TURN sont temporaires : on les renouvelle toutes les ~15 min (ou à la demande).
    var ICE_MAX_AGE_MS = 15 * 60 * 1000;
    function getIceConfig(forceRefresh) {
        var fresh = S.iceConfig && (Date.now() - S.iceConfigAt) < ICE_MAX_AGE_MS;
        if (fresh && !forceRefresh) return Promise.resolve(S.iceConfig);
        return api('/ice-config').then(function (cfg) {
            S.iceConfig = cfg; S.iceConfigAt = Date.now();
            if (cfg && cfg.has_turn === false && window.console) {
                console.warn('[MindusCall] Aucun serveur TURN configuré : les appels internationaux peuvent échouer.');
            }
            return cfg;
        }).catch(function () {
            return S.iceConfig || { iceServers: [], iceTransportPolicy: 'all' };
        });
    }

    function isCaller() { return !!S.call && String(S.call.caller_id) === String(CFG.userId); }

    function createPeerConnection() {
        return getIceConfig().then(function (cfg) {
            var pc = new RTCPeerConnection({
                iceServers: cfg.iceServers || [],
                iceTransportPolicy: cfg.iceTransportPolicy || 'all',
                bundlePolicy: 'max-bundle',
                rtcpMuxPolicy: 'require',
                iceCandidatePoolSize: 4
            });
            S.pc = pc;
            S.pendingCandidates = [];
            S.outCandidates = [];
            S.remote = new MediaStream();
            els.remote.srcObject = S.remote;

            if (S.local) S.local.getTracks().forEach(function (tr) { pc.addTrack(tr, S.local); });

            pc.ontrack = function (ev) {
                if (ev.track && !S.remote.getTracks().some(function (x) { return x.id === ev.track.id; })) S.remote.addTrack(ev.track);
                ev.track.onunmute = updateRemoteView;
                ev.track.onended = updateRemoteView;
                var p = els.remote.play(); if (p && p.catch) p.catch(function () { /* geste requis */ });
                updateRemoteView();
            };
            pc.onicecandidate = function (ev) {
                if (!ev.candidate) return;
                S.outCandidates.push({ kind: 'candidate', payload: ev.candidate.toJSON ? ev.candidate.toJSON() : ev.candidate });
                if (!S.flushTimer) S.flushTimer = setTimeout(flushCandidates, 150);
            };
            pc.onconnectionstatechange = onConnectionState;
            return pc;
        });
    }

    function sendSignals(list) {
        if (!S.call || !list.length) return Promise.resolve();
        var uuid = S.call.uuid;
        S.sendChain = S.sendChain.then(function () {
            return api('/' + uuid + '/signal', { method: 'POST', body: { signals: list } });
        }).catch(function (err) {
            if (err && (err.code === 'call_over' || err.code === 'gone')) handleRemoteEnd('ended');
        });
        return S.sendChain;
    }
    function flushCandidates() {
        S.flushTimer = null;
        if (!S.outCandidates.length) return;
        var batch = S.outCandidates.splice(0, S.outCandidates.length);
        sendSignals(batch);
    }

    function addRemoteCandidate(cand) {
        if (!S.pc) return Promise.resolve();
        if (!S.pc.remoteDescription) { S.pendingCandidates.push(cand); return Promise.resolve(); }
        return S.pc.addIceCandidate(cand).catch(function () { /* candidat obsolète */ });
    }
    function drainCandidates() {
        var list = S.pendingCandidates.splice(0, S.pendingCandidates.length);
        return Promise.all(list.map(addRemoteCandidate));
    }

    function handleSignal(sig) {
        // traitement strictement séquentiel
        S.signalChain = S.signalChain.then(function () {
            if (!S.pc || S.finishing) return;
            var p = sig.payload;
            if (sig.kind === 'offer') {
                return S.pc.setRemoteDescription(p).then(function () {
                    return drainCandidates();
                }).then(function () {
                    return S.pc.createAnswer();
                }).then(function (answer) {
                    return S.pc.setLocalDescription(answer);
                }).then(function () {
                    var ld = S.pc.localDescription;
                    return sendSignals([{ kind: 'answer', payload: { type: ld.type, sdp: ld.sdp } }]);
                });
            }
            if (sig.kind === 'answer') {
                if (S.pc.signalingState !== 'have-local-offer') return;
                return S.pc.setRemoteDescription(p).then(drainCandidates);
            }
            if (sig.kind === 'candidate') return addRemoteCandidate(p);
            if (sig.kind === 'media') {
                S.remoteMedia = { audio: p.audio !== false, video: p.video !== false };
                updateRemoteView();
            }
        }).catch(function (err) {
            console.warn('[MindusCall] signal error', sig.kind, err);
        });
        return S.signalChain;
    }

    function sendMediaState() {
        if (!S.call) return;
        var hasCam = !!(S.local && S.local.getVideoTracks().length);
        sendSignals([{ kind: 'media', payload: { audio: S.micOn, video: hasCam ? (S.camOn || S.sharing) : false } }]);
    }

    /**
     * Redémarrage ICE (réseau qui change : Wi-Fi -> 4G, coupure brève, appel international…).
     * Seul l'appelant crée la nouvelle offre ; l'appelé répond avec le code existant.
     */
    function tryIceRestart() {
        if (!S.pc || S.finishing || !isCaller()) return false;
        if (S.iceRestarts >= 3) return false;
        if (S.restarting) return true;
        S.restarting = true; S.iceRestarts++;
        var pc = S.pc;
        getIceConfig(true).then(function (cfg) {
            try {
                if (cfg && pc.setConfiguration) {
                    var conf = pc.getConfiguration ? pc.getConfiguration() : {};
                    conf.iceServers = cfg.iceServers || conf.iceServers;
                    pc.setConfiguration(conf);
                }
            } catch (e) { /* non bloquant */ }
            return pc.createOffer({ iceRestart: true });
        }).then(function (offer) {
            return pc.setLocalDescription(offer);
        }).then(function () {
            var ld = pc.localDescription;
            return sendSignals([{ kind: 'offer', payload: { type: ld.type, sdp: ld.sdp } }]);
        }).catch(function (err) {
            console.warn('[MindusCall] ICE restart failed', err);
        }).then(function () { S.restarting = false; });
        return true;
    }

    function onConnectionState() {
        if (!S.pc || S.finishing) return;
        var st = S.pc.connectionState;
        if (st === 'connected') {
            clearTimeout(S.connectTimeout); clearTimeout(S.disconnectTimeout); clearTimeout(S.restartTimer);
            S.iceRestarts = 0; S.restarting = false;
            showBanner('');
            if (S.phase !== 'active') becomeActive();
        } else if (st === 'disconnected') {
            showBanner(t('reconnecting'));
            clearTimeout(S.restartTimer);
            // 2,5 s de patience (les micro-coupures se réparent seules), puis on relance ICE
            S.restartTimer = setTimeout(function () {
                if (S.pc && S.pc.connectionState !== 'connected') tryIceRestart();
            }, 2500);
            clearTimeout(S.disconnectTimeout);
            S.disconnectTimeout = setTimeout(function () {
                if (S.pc && S.pc.connectionState !== 'connected') finish('failed');
            }, 25000);
        } else if (st === 'failed') {
            showBanner(t('reconnecting'));
            clearTimeout(S.restartTimer);
            var restarting = tryIceRestart();
            if (restarting || !isCaller()) {
                // l'appelant relance ICE ; l'appelé attend sa nouvelle offre
                clearTimeout(S.disconnectTimeout);
                S.disconnectTimeout = setTimeout(function () {
                    if (S.pc && S.pc.connectionState !== 'connected') finish('failed');
                }, 20000);
            } else {
                finish('failed');
            }
        }
    }

    function becomeActive() {
        setPhase('active');
        stopTone();
        S.startedAt = Date.now();
        setStatus(t('in_call') + ' · 00:00', 'ok');
        updateRemoteView();
        sendMediaState();
        clearInterval(S.timerInterval);
        S.timerInterval = setInterval(function () {
            setStatus(t('in_call') + ' · ' + fmtDuration((Date.now() - S.startedAt) / 1000), 'ok');
        }, 1000);
        clearInterval(S.statsTimer);
        S.statsTimer = setInterval(sampleQuality, 3000);
        acquireWakeLock();
    }

    function sampleQuality() {
        if (!S.pc || S.phase !== 'active') return;
        S.pc.getStats().then(function (report) {
            var rtt = null, lost = 0, recv = 0;
            report.forEach(function (r) {
                if (r.type === 'candidate-pair' && r.state === 'succeeded' && r.currentRoundTripTime != null) rtt = r.currentRoundTripTime * 1000;
                if (r.type === 'inbound-rtp' && !r.isRemote) { lost += r.packetsLost || 0; recv += r.packetsReceived || 0; }
            });
            var dl = lost - (S.lastStats ? S.lastStats.lost : 0), dr = recv - (S.lastStats ? S.lastStats.recv : 0);
            S.lastStats = { lost: lost, recv: recv };
            var ratio = (dl + dr) > 0 ? dl / (dl + dr) : 0;
            var q = 'good';
            if ((rtt != null && rtt > 400) || ratio > 0.08) q = 'poor';
            else if ((rtt != null && rtt > 180) || ratio > 0.03) q = 'fair';
            els.quality.setAttribute('data-q', q);
            adaptVideoQuality(q);
        }).catch(function () { /* ignore */ });
    }

    /**
     * Qualité adaptative : sur une liaison faible (longue distance, 3G/4G chargée) on
     * réduit le débit / la résolution de la vidéo envoyée pour préserver l'audio ; on
     * rétablit la qualité normale quand la liaison redevient bonne.
     */
    function adaptVideoQuality(q) {
        if (!S.pc || !S.pc.getSenders) return;
        var wantLow = (q === 'poor');
        if (wantLow === S.lowBandwidth) return;
        if (!wantLow && q !== 'good') return;          // on ne remonte que lorsque c'est franchement bon
        S.lowBandwidth = wantLow;
        S.pc.getSenders().forEach(function (sender) {
            if (!sender.track || sender.track.kind !== 'video' || !sender.getParameters) return;
            try {
                var params = sender.getParameters();
                if (!params.encodings || !params.encodings.length) params.encodings = [{}];
                if (wantLow) { params.encodings[0].maxBitrate = 250000; params.encodings[0].scaleResolutionDownBy = 2; }
                else { delete params.encodings[0].maxBitrate; params.encodings[0].scaleResolutionDownBy = 1; }
                sender.setParameters(params).catch(function () { /* non supporté */ });
            } catch (e) { /* ignore */ }
        });
    }

    function acquireWakeLock() {
        try {
            if (navigator.wakeLock && navigator.wakeLock.request) {
                navigator.wakeLock.request('screen').then(function (lock) { S.wakeLock = lock; }).catch(function () { /* ignore */ });
            }
        } catch (e) { /* ignore */ }
    }
    function releaseWakeLock() {
        try { if (S.wakeLock) S.wakeLock.release(); } catch (e) { /* ignore */ }
        S.wakeLock = null;
    }

    // Verrou inter-onglets : évite qu'un 2e onglet ne termine un appel en cours
    var LOCK_KEY = 'mf_call_lock';
    function writeLock() { try { localStorage.setItem(LOCK_KEY, JSON.stringify({ uuid: S.call && S.call.uuid, ts: Date.now() })); } catch (e) { /* ignore */ } }
    function clearLock() { try { localStorage.removeItem(LOCK_KEY); } catch (e) { /* ignore */ } }
    function lockIsFresh() {
        try {
            var v = JSON.parse(localStorage.getItem(LOCK_KEY) || 'null');
            return !!(v && Date.now() - v.ts < 6000);
        } catch (e) { return false; }
    }
    function startLock() { writeLock(); clearInterval(S.lockTimer); S.lockTimer = setInterval(writeLock, 2000); }

    // ------------------------------------------------------------
    // SONDAGE DE SIGNALISATION (HTTP, via la plateforme)
    // ------------------------------------------------------------
    function schedulePoll(delay) {
        clearTimeout(S.pollTimer);
        S.pollTimer = setTimeout(pollSignals, delay);
    }

    function pollSignals() {
        if (!S.call || S.finishing) return;
        var uuid = S.call.uuid;
        api('/' + uuid + '/signals?after=' + S.sinceId).then(function (d) {
            if (!S.call || S.call.uuid !== uuid || S.finishing) return;
            S.pollErrors = 0;
            var chain = Promise.resolve();
            d.signals.forEach(function (sig) {
                S.sinceId = Math.max(S.sinceId, sig.id);
                chain = chain.then(function () { return handleSignal(sig); });
            });
            return chain.then(function () { handleServerStatus(d); });
        }).catch(function (err) {
            if (S.finishing) return;
            if (err && (err.status === 404 || err.status === 401)) { handleRemoteEnd('ended'); return; }
            S.pollErrors++;
            if (S.pollErrors >= 10) { finish('failed'); return; }
        }).then(function () {
            if (S.call && !S.finishing) schedulePoll(S.phase === 'active' ? 2000 : 700);
        });
    }

    function handleServerStatus(d) {
        if (S.finishing) return;
        if (d.status === 'active' && S.phase === 'outgoing') {
            // le destinataire a décroché : l'établissement de la liaison commence
            setPhase('connecting');
            setStatus(t('connecting'), '');
            stopTone();
            els.phAvatar.className = 'mfc-avatar-wrap';
            armConnectTimeout();
        }
        if (d.status === 'rejected') handleRemoteEnd('declined');
        else if (d.status === 'missed') handleRemoteEnd(S.phase === 'outgoing' ? 'noanswer' : 'ended');
        else if (d.status === 'ended') handleRemoteEnd('ended');
    }

    function armConnectTimeout() {
        clearTimeout(S.connectTimeout);
        S.connectTimeout = setTimeout(function () {
            if (S.phase !== 'active' && S.call && !S.finishing) finish('failed');
        }, 45000);
    }

    function handleRemoteEnd(kind) {
        if (S.finishing || S.phase === 'idle') return;
        finish(kind, { remote: true });
    }

    // ------------------------------------------------------------
    // APPEL SORTANT
    // ------------------------------------------------------------
    function start(userId, callType, opts) {
        opts = opts || {};
        callType = callType === 'audio' ? 'audio' : 'video';
        buildUI();
        if (S.phase !== 'idle' || S.idleBusy) { toast(t('you_busy'), 'warn'); return Promise.resolve(false); }
        if (String(userId) === String(CFG.userId)) return Promise.resolve(false);

        S.idleBusy = true;
        var name = opts.name || '';
        var media;

        return getMedia(callType === 'video').then(function (m) {
            media = m;
            return api('/start', { method: 'POST', body: { callee_id: userId, call_type: callType } });
        }).then(function (res) {
            var call = res.call;
            // L'autre personne était déjà en train de m'appeler : on bascule sur l'appel entrant
            if (call.caller_id !== CFG.userId && String(call.caller_id) !== String(CFG.userId)) {
                media.stream.getTracks().forEach(function (tr) { tr.stop(); });
                S.idleBusy = false;
                checkIncoming();
                return false;
            }
            resetCallState();
            S.call = call;
            S.peer = { id: userId, name: name || (call.other_user && (call.other_user.name || call.other_user.username)) || '' };
            S.type = callType;
            S.local = media.stream;
            S.camOn = media.hasVideo; S.micOn = true;
            if (media.downgraded) toast(t('no_camera_audio'), 'warn');
            stopIncomingPolling();
            setPhase('outgoing');
            showCallScreen();
            setStatus(t('calling'), '');
            startTone('out');
            startLock();

            return createPeerConnection().then(function (pc) {
                return pc.createOffer({ offerToReceiveAudio: true, offerToReceiveVideo: callType === 'video' });
            }).then(function (offer) {
                return S.pc.setLocalDescription(offer);
            }).then(function () {
                var ld = S.pc.localDescription;
                return sendSignals([{ kind: 'offer', payload: { type: ld.type, sdp: ld.sdp } }]);
            }).then(function () {
                S.idleBusy = false;
                setStatus(t('ringing'), '');
                schedulePoll(500);
                return true;
            });
        }).catch(function (err) {
            S.idleBusy = false;
            if (media && media.stream && S.phase === 'idle') media.stream.getTracks().forEach(function (tr) { tr.stop(); });
            if (S.phase !== 'idle') { finish('failed'); return false; }
            if (err && err.code === 'busy') toast((name || '') + ' ' + t('is_busy'), 'warn');
            else if (err && err.code === 'already_in_call') toast(t('you_busy'), 'warn');
            else if (err && err.status) toast(t('cannot_start'), 'error');
            else if (err && err.name && /Error|Context|Denied/i.test(err.name) && !err.status) toast(mediaErrorMessage(err), 'error');
            else toast(t('network_error'), 'error');
            return false;
        });
    }

    // ------------------------------------------------------------
    // APPEL ENTRANT
    // ------------------------------------------------------------
    var incomingDelay = 3000;

    function startIncomingPolling() {
        stopIncomingPolling();
        var tick = function () {
            if (S.phase === 'idle') checkIncoming();
            S.incomingTimer = setTimeout(tick, document.hidden ? incomingDelay * 2 : incomingDelay);
        };
        S.incomingTimer = setTimeout(tick, 600);
    }
    function stopIncomingPolling() { clearTimeout(S.incomingTimer); S.incomingTimer = null; }

    function checkIncoming() {
        if (S.phase !== 'idle' || S.idleBusy) return;
        api('/incoming').then(function (d) {
            if (S.phase !== 'idle' || S.idleBusy || !d.calls.length) return;
            showIncoming(d.calls[0]);
        }).catch(function (err) {
            if (err && err.status === 401) stopIncomingPolling();
        });
    }

    function showIncoming(call) {
        buildUI();
        resetCallState();
        S.call = call;
        var other = call.other_user || {};
        S.peer = { id: other.id || call.caller_id, name: other.name || other.username || '' };
        S.type = call.call_type === 'audio' ? 'audio' : 'video';
        setPhase('incoming');

        els.inAvatar.innerHTML = avatarHtml(S.peer.id, S.peer.name, '');
        els.inLabel.textContent = S.type === 'video' ? t('incoming_video') : t('incoming_audio');
        els.inName.textContent = S.peer.name;
        els.audioOnly.hidden = S.type !== 'video';
        els.accept.querySelector('svg').parentNode.innerHTML = svg(S.type === 'video' ? 'video' : 'phone');
        setMode('incoming');
        startTone('in');
        flashTitle('📞 ' + S.peer.name);
        try { els.accept.focus(); } catch (e) { /* ignore */ }

        if (document.hidden && window.Notification && Notification.permission === 'granted') {
            try {
                var n = new Notification(S.peer.name, { body: els.inLabel.textContent, tag: 'mf-call', requireInteraction: true });
                n.onclick = function () { window.focus(); n.close(); };
            } catch (e) { /* ignore */ }
        }

        // L'appelant peut raccrocher ou la sonnerie peut expirer : on surveille
        clearInterval(S.incomingWatch);
        var uuid = call.uuid;
        S.incomingWatch = setInterval(function () {
            if (S.phase !== 'incoming' || !S.call || S.call.uuid !== uuid) { clearInterval(S.incomingWatch); return; }
            api('/incoming').then(function (d) {
                var still = d.calls.some(function (c) { return c.uuid === uuid; });
                if (!still && S.phase === 'incoming') { dismissIncoming(true); }
            }).catch(function () { /* réessaie */ });
        }, 1500);
    }

    function dismissIncoming(missed) {
        clearInterval(S.incomingWatch);
        stopTone(); stopTitleFlash();
        var peer = S.peer;
        resetCallState();
        setPhase('idle');
        setMode('idle');
        if (missed) toast(t('missed_call') + (peer && peer.name ? ' · ' + peer.name : ''), 'warn');
        emit({ type: 'ended', kind: 'missed', peer: peer });
    }

    function declineIncoming() {
        if (S.phase !== 'incoming' || !S.call) return;
        var uuid = S.call.uuid, peer = S.peer;
        clearInterval(S.incomingWatch);
        stopTone(); stopTitleFlash();
        api('/' + uuid + '/reject', { method: 'POST' }).catch(function () { /* ignore */ });
        resetCallState();
        setPhase('idle'); setMode('idle');
        emit({ type: 'ended', kind: 'declined', peer: peer });
    }

    function acceptIncoming(audioOnly) {
        if (S.phase !== 'incoming' || !S.call || S.idleBusy) return;
        var call = S.call;
        S.idleBusy = true;
        stopTone(); stopTitleFlash();
        clearInterval(S.incomingWatch);

        getMedia(S.type === 'video' && !audioOnly).then(function (m) {
            return api('/' + call.uuid + '/accept', { method: 'POST' }).then(function () { return m; }, function (err) {
                m.stream.getTracks().forEach(function (tr) { tr.stop(); });
                throw err;
            });
        }).then(function (m) {
            S.local = m.stream;
            // S.type reste le type de l'appel : même en répondant « voix seule », on voit la vidéo de l'appelant
            S.camOn = m.hasVideo; S.micOn = true;
            if (m.downgraded) toast(t('no_camera_audio'), 'warn');
            S.idleBusy = false;
            S.sinceId = 0;
            setPhase('connecting');
            showCallScreen();
            els.phAvatar.className = 'mfc-avatar-wrap';
            setStatus(t('connecting'), '');
            startLock();
            armConnectTimeout();
            return createPeerConnection().then(function () { schedulePoll(0); });
        }).catch(function (err) {
            S.idleBusy = false;
            if (err && err.status) {                       // appel déjà terminé / pris ailleurs
                toast(t('call_unavailable'), 'warn');
                dismissIncoming(false);
            } else {                                       // refus de permission : on garde l'écran d'appel
                toast(mediaErrorMessage(err), 'error');
                if (S.phase === 'incoming') {
                    startTone('in');
                    showIncoming(call);
                }
            }
        });
    }

    // ------------------------------------------------------------
    // COMMANDES PENDANT L'APPEL
    // ------------------------------------------------------------
    function toggleMic() {
        if (!S.local) return;
        S.micOn = !S.micOn;
        S.local.getAudioTracks().forEach(function (tr) { tr.enabled = S.micOn; });
        refreshControls();
        sendMediaState();
    }

    function toggleCam() {
        if (!S.local || S.sharing) return;
        S.camOn = !S.camOn;
        S.local.getVideoTracks().forEach(function (tr) { tr.enabled = S.camOn; });
        refreshControls();
        sendMediaState();
    }

    function videoSender() {
        return S.pc && S.pc.getSenders().find(function (s) { return s.track && s.track.kind === 'video'; });
    }

    function toggleScreen() {
        var sender = videoSender();
        if (!sender) return;
        if (S.sharing) {
            var cam = S.camTrack;
            S.sharing = false;
            if (S.screenTrack) { try { S.screenTrack.stop(); } catch (e) { /* ignore */ } S.screenTrack = null; }
            if (cam) sender.replaceTrack(cam).catch(function () { /* ignore */ });
            els.localVideo.srcObject = S.local;
            els.local.classList.remove('is-screen');
            refreshControls();
            sendMediaState();
            return;
        }
        navigator.mediaDevices.getDisplayMedia({ video: true }).then(function (ds) {
            var track = ds.getVideoTracks()[0];
            S.camTrack = sender.track;
            S.screenTrack = track;
            S.sharing = true;
            track.onended = function () { if (S.sharing) toggleScreen(); };
            return sender.replaceTrack(track).then(function () {
                els.localVideo.srcObject = new MediaStream([track]);
                els.local.classList.add('is-screen');
                refreshControls();
                sendMediaState();
            });
        }).catch(function () { /* annulé par l'utilisateur */ });
    }

    function flipCamera() {
        var sender = videoSender();
        if (!sender || S.sharing) return;
        var next = S.facing === 'user' ? 'environment' : 'user';
        navigator.mediaDevices.getUserMedia({ video: { facingMode: { ideal: next } }, audio: false }).then(function (ns) {
            var track = ns.getVideoTracks()[0];
            var old = S.local.getVideoTracks()[0];
            track.enabled = S.camOn;
            return sender.replaceTrack(track).then(function () {
                if (old) { S.local.removeTrack(old); old.stop(); }
                S.local.addTrack(track);
                S.facing = next;
                els.localVideo.srcObject = S.local;
                els.localVideo.style.transform = next === 'user' ? 'scaleX(-1)' : 'none';
            });
        }).catch(function () { /* ignore */ });
    }

    function hangup() {
        if (S.phase === 'idle' || S.finishing) return;
        if (S.phase === 'incoming') { declineIncoming(); return; }
        finish('hangup');
    }

    // ------------------------------------------------------------
    // FIN D'APPEL
    // ------------------------------------------------------------
    function resetCallState() {
        clearTimeout(S.pollTimer); clearTimeout(S.flushTimer); clearTimeout(S.connectTimeout); clearTimeout(S.disconnectTimeout); clearTimeout(S.restartTimer);
        S.iceRestarts = 0; S.restarting = false; S.lowBandwidth = false; S.restartTimer = null;
        clearInterval(S.timerInterval); clearInterval(S.statsTimer); clearInterval(S.incomingWatch); clearInterval(S.lockTimer);
        S.pollTimer = S.flushTimer = S.connectTimeout = S.disconnectTimeout = null;
        S.timerInterval = S.statsTimer = S.incomingWatch = S.lockTimer = null;
        S.call = null; S.peer = null; S.sinceId = 0; S.pollErrors = 0;
        S.pendingCandidates = []; S.outCandidates = [];
        S.sendChain = Promise.resolve(); S.signalChain = Promise.resolve();
        S.remoteMedia = { audio: true, video: true };
        S.micOn = true; S.camOn = true; S.lastStats = null; S.finishing = false;
        S.startedAt = 0; S.remoteVideoVisible = false;
    }

    /**
     * Termine proprement l'appel (idempotent).
     * kind : hangup | declined | noanswer | ended | failed
     */
    function finish(kind, opts) {
        if (S.finishing || S.phase === 'idle') return;
        opts = opts || {};
        S.finishing = true;
        var call = S.call, peer = S.peer;
        var wasActive = S.phase === 'active';
        var duration = S.startedAt ? Math.round((Date.now() - S.startedAt) / 1000) : 0;

        stopTone(); stopTitleFlash();
        if (wasActive || kind === 'ended' || kind === 'declined') playEndTone();

        // informer le serveur (sauf si c'est lui qui nous l'a appris)
        if (call && !opts.remote) {
            api('/' + call.uuid + '/end', { method: 'POST', keepalive: true }).catch(function () { /* ignore */ });
        }

        clearTimeout(S.pollTimer); clearTimeout(S.flushTimer); clearTimeout(S.connectTimeout); clearTimeout(S.disconnectTimeout);
        clearInterval(S.timerInterval); clearInterval(S.statsTimer); clearInterval(S.lockTimer);
        if (S.pc) {
            S.pc.onconnectionstatechange = null; S.pc.ontrack = null; S.pc.onicecandidate = null;
            try { S.pc.close(); } catch (e) { /* ignore */ }
            S.pc = null;
        }
        releaseMedia();
        releaseWakeLock();
        clearLock();

        setMode('idle');
        showBanner('');

        var message = null, level = '';
        if (kind === 'declined') { message = t('call_declined'); level = 'warn'; }
        else if (kind === 'noanswer') { message = t('no_answer'); level = 'warn'; }
        else if (kind === 'failed') { message = t('call_failed'); level = 'error'; }
        else { message = t('call_ended') + (duration ? ' · ' + fmtDuration(duration) : ''); }
        toast(message, level);

        resetCallState();
        setPhase('idle');
        emit({ type: 'ended', kind: kind, peer: peer, duration: duration, callType: S.type });
        startIncomingPolling();
    }

    // ------------------------------------------------------------
    // INITIALISATION
    // ------------------------------------------------------------
    function cleanupOrphan() {
        // Un appel resté ouvert côté serveur après un rechargement de page ne peut plus être repris : on le ferme.
        if (lockIsFresh()) return;
        api('/active').then(function (d) {
            var c = d.call;
            if (!c) return;
            if (c.status === 'active' || (c.status === 'ringing' && c.is_caller)) {
                api('/' + c.uuid + '/end', { method: 'POST' }).catch(function () { /* ignore */ });
            }
        }).catch(function () { /* ignore */ });
    }

    function init() {
        buildUI();
        cleanupOrphan();
        startIncomingPolling();

        window.addEventListener('pagehide', function () {
            if (S.call && (S.phase === 'outgoing' || S.phase === 'connecting' || S.phase === 'active')) {
                try { navigator.sendBeacon('/api/calls/' + S.call.uuid + '/end'); } catch (e) { /* ignore */ }
            }
        });
        document.addEventListener('visibilitychange', function () {
            if (!document.hidden) {
                if (S.phase === 'idle') checkIncoming();
                if (S.phase === 'active' && !S.wakeLock) acquireWakeLock();
            }
        });
    }

    window.MindusCall = {
        start: start,
        hangup: hangup,
        isBusy: function () { return S.phase !== 'idle' || S.idleBusy; },
        phase: function () { return S.phase; }
    };

    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
    else init();
})();
