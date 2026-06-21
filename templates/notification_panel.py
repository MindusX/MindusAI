<!-- ============================================================
     PANEL DE NOTIFICATIONS - Mindus Forge
     Ce fichier est inclus dans toutes les pages via {% include 'notifications_panel.html' %}
     ============================================================ -->

<!-- Structure HTML du Panneau de Notifications -->
<div id="notifications-panel" class="notifications-panel hidden">
    <div class="notifications-overlay" id="notifications-overlay"></div>
    <div class="notifications-drawer">
        <!-- En-tête -->
        <div class="notifications-header">
            <div class="notifications-title">
                <i data-lucide="bell" class="w-5 h-5"></i>
                <h3>Notifications</h3>
                <span id="notif-badge-header" class="notif-badge">0</span>
            </div>
            <div class="notifications-actions">
                <button id="mark-all-read-btn" class="notif-action-btn" title="Tout marquer comme lu">
                    <i data-lucide="check-double" class="w-4 h-4"></i>
                    <span>Marquer tout lu</span>
                </button>
                <button id="close-notifications-btn" class="notif-close-btn">
                    <i data-lucide="x" class="w-5 h-5"></i>
                </button>
            </div>
        </div>

        <!-- Liste des notifications -->
        <div id="notifications-list" class="notifications-list">
            <div class="notif-loading">
                <div class="loading-spinner"></div>
                <p>Chargement des notifications...</p>
            </div>
        </div>

        <!-- Pied de page -->
        <div class="notifications-footer">
            <button id="load-more-btn" class="notif-load-more-btn hidden">
                <i data-lucide="chevron-down" class="w-4 h-4"></i>
                Voir plus
            </button>
            <button id="delete-all-btn" class="notif-delete-all-btn">
                <i data-lucide="trash-2" class="w-4 h-4"></i>
                Supprimer toutes
            </button>
        </div>
    </div>
</div>

<!-- ============================================================
     STYLES CSS DU PANEL
     ============================================================ -->
<style>
    /* Overlay de fond */
    .notifications-overlay {
        position: fixed;
        top: 0;
        left: 0;
        width: 100%;
        height: 100%;
        background: rgba(0, 0, 0, 0.3);
        backdrop-filter: blur(4px);
        z-index: 999;
        opacity: 0;
        visibility: hidden;
        transition: all 0.3s ease;
    }
    
    .notifications-overlay.active {
        opacity: 1;
        visibility: visible;
    }

    /* Drawer latéral (comme une sidebar) */
    .notifications-drawer {
        position: fixed;
        top: 0;
        right: -420px;
        width: 400px;
        max-width: 90vw;
        height: 100vh;
        background: rgba(255, 255, 255, 0.98);
        backdrop-filter: blur(20px);
        border-left: 1px solid rgba(0, 0, 0, 0.08);
        box-shadow: -10px 0 30px rgba(0, 0, 0, 0.15);
        z-index: 1000;
        transition: right 0.3s cubic-bezier(0.4, 0, 0.2, 1);
        display: flex;
        flex-direction: column;
        font-family: 'Inter', sans-serif;
    }
    
    .notifications-panel.active .notifications-drawer {
        right: 0;
    }

    /* En-tête */
    .notifications-header {
        display: flex;
        justify-content: space-between;
        align-items: center;
        padding: 1.25rem 1.5rem;
        border-bottom: 1px solid rgba(0, 0, 0, 0.06);
        flex-shrink: 0;
        background: white;
        border-radius: 0 0 0 0;
    }
    
    .notifications-title {
        display: flex;
        align-items: center;
        gap: 0.75rem;
    }
    
    .notifications-title h3 {
        font-size: 1.125rem;
        font-weight: 700;
        color: #0f172a;
        margin: 0;
    }
    
    .notif-badge {
        display: inline-flex;
        align-items: center;
        justify-content: center;
        min-width: 22px;
        height: 22px;
        padding: 0 6px;
        background: #ef4444;
        color: white;
        font-size: 0.7rem;
        font-weight: 600;
        border-radius: 9999px;
        line-height: 1;
    }
    
    .notifications-actions {
        display: flex;
        align-items: center;
        gap: 0.5rem;
    }
    
    .notif-action-btn {
        display: flex;
        align-items: center;
        gap: 0.4rem;
        padding: 0.4rem 0.8rem;
        border: none;
        background: transparent;
        color: #64748b;
        font-size: 0.75rem;
        font-weight: 500;
        cursor: pointer;
        border-radius: 8px;
        transition: all 0.2s;
        font-family: 'Inter', sans-serif;
    }
    
    .notif-action-btn:hover {
        background: #f1f5f9;
        color: #1e293b;
    }
    
    .notif-close-btn {
        display: flex;
        align-items: center;
        justify-content: center;
        width: 36px;
        height: 36px;
        border: none;
        background: transparent;
        color: #64748b;
        cursor: pointer;
        border-radius: 8px;
        transition: all 0.2s;
    }
    
    .notif-close-btn:hover {
        background: #f1f5f9;
        color: #1e293b;
    }

    /* Liste des notifications */
    .notifications-list {
        flex: 1;
        overflow-y: auto;
        padding: 0.5rem 0;
    }
    
    .notifications-list::-webkit-scrollbar {
        width: 4px;
    }
    
    .notifications-list::-webkit-scrollbar-track {
        background: transparent;
    }
    
    .notifications-list::-webkit-scrollbar-thumb {
        background: #d1d5db;
        border-radius: 10px;
    }

    /* Élément de notification */
    .notif-item {
        display: flex;
        gap: 0.75rem;
        padding: 0.75rem 1.5rem;
        cursor: pointer;
        transition: all 0.15s ease;
        border-left: 3px solid transparent;
        position: relative;
    }
    
    .notif-item:hover {
        background: #f8fafc;
    }
    
    .notif-item.unread {
        background: #f0f9ff;
        border-left-color: #3b82f6;
    }
    
    .notif-item.unread:hover {
        background: #e0f2fe;
    }
    
    .notif-icon {
        flex-shrink: 0;
        width: 40px;
        height: 40px;
        border-radius: 10px;
        display: flex;
        align-items: center;
        justify-content: center;
        margin-top: 2px;
    }
    
    .notif-icon.success { background: #d1fae5; color: #059669; }
    .notif-icon.error { background: #fee2e2; color: #dc2626; }
    .notif-icon.info { background: #dbeafe; color: #2563eb; }
    .notif-icon.warning { background: #fef3c7; color: #d97706; }
    .notif-icon.system { background: #f1f5f9; color: #475569; }
    
    .notif-content {
        flex: 1;
        min-width: 0;
    }
    
    .notif-title {
        font-weight: 600;
        color: #0f172a;
        font-size: 0.875rem;
        margin-bottom: 2px;
    }
    
    .notif-message {
        color: #475569;
        font-size: 0.8125rem;
        line-height: 1.4;
        display: -webkit-box;
        -webkit-line-clamp: 2;
        -webkit-box-orient: vertical;
        overflow: hidden;
    }
    
    .notif-time {
        color: #94a3b8;
        font-size: 0.7rem;
        margin-top: 4px;
    }
    
    .notif-actions {
        display: flex;
        gap: 0.25rem;
        flex-shrink: 0;
        opacity: 0;
        transition: opacity 0.2s;
    }
    
    .notif-item:hover .notif-actions {
        opacity: 1;
    }
    
    .notif-action-icon {
        width: 28px;
        height: 28px;
        border: none;
        background: transparent;
        color: #94a3b8;
        cursor: pointer;
        border-radius: 6px;
        display: flex;
        align-items: center;
        justify-content: center;
        transition: all 0.2s;
    }
    
    .notif-action-icon:hover {
        background: #f1f5f9;
        color: #1e293b;
    }
    
    .notif-action-icon.delete:hover {
        background: #fee2e2;
        color: #dc2626;
    }
    
    .notif-action-icon.read:hover {
        background: #d1fae5;
        color: #059669;
    }

    /* État vide */
    .notif-empty {
        display: flex;
        flex-direction: column;
        align-items: center;
        justify-content: center;
        padding: 3rem 1.5rem;
        color: #94a3b8;
        text-align: center;
    }
    
    .notif-empty i {
        width: 48px;
        height: 48px;
        margin-bottom: 1rem;
        color: #cbd5e1;
    }
    
    .notif-empty p {
        font-size: 0.875rem;
    }
    
    .notif-empty .sub {
        font-size: 0.75rem;
        color: #cbd5e1;
        margin-top: 0.25rem;
    }

    /* État de chargement */
    .notif-loading {
        display: flex;
        flex-direction: column;
        align-items: center;
        justify-content: center;
        padding: 3rem 1.5rem;
        color: #94a3b8;
    }
    
    .notif-loading .loading-spinner {
        width: 32px;
        height: 32px;
        border: 3px solid #e2e8f0;
        border-top-color: #3b82f6;
        border-radius: 50%;
        animation: spin 0.8s linear infinite;
        margin-bottom: 0.75rem;
    }
    
    @keyframes spin {
        to { transform: rotate(360deg); }
    }

    /* Pied de page */
    .notifications-footer {
        display: flex;
        justify-content: space-between;
        align-items: center;
        padding: 0.75rem 1.5rem;
        border-top: 1px solid rgba(0, 0, 0, 0.06);
        flex-shrink: 0;
        background: white;
    }
    
    .notif-load-more-btn {
        display: flex;
        align-items: center;
        gap: 0.4rem;
        padding: 0.4rem 1rem;
        border: none;
        background: transparent;
        color: #3b82f6;
        font-size: 0.75rem;
        font-weight: 500;
        cursor: pointer;
        border-radius: 8px;
        transition: all 0.2s;
        font-family: 'Inter', sans-serif;
    }
    
    .notif-load-more-btn:hover {
        background: #eff6ff;
    }
    
    .notif-load-more-btn.hidden {
        display: none;
    }
    
    .notif-delete-all-btn {
        display: flex;
        align-items: center;
        gap: 0.4rem;
        padding: 0.4rem 0.8rem;
        border: none;
        background: transparent;
        color: #94a3b8;
        font-size: 0.7rem;
        font-weight: 500;
        cursor: pointer;
        border-radius: 8px;
        transition: all 0.2s;
        font-family: 'Inter', sans-serif;
    }
    
    .notif-delete-all-btn:hover {
        background: #fee2e2;
        color: #dc2626;
    }

    /* Responsive */
    @media (max-width: 640px) {
        .notifications-drawer {
            width: 100%;
            max-width: 100%;
            right: -100%;
            border-left: none;
            border-radius: 0;
        }
        
        .notifications-panel.active .notifications-drawer {
            right: 0;
        }
        
        .notifications-header {
            padding: 1rem 1rem;
        }
        
        .notif-item {
            padding: 0.75rem 1rem;
        }
        
        .notifications-footer {
            padding: 0.75rem 1rem;
        }
        
        .notif-action-btn span {
            display: none;
        }
    }
</style>

<!-- ============================================================
     JAVASCRIPT - GESTION DES NOTIFICATIONS
     ============================================================ -->
<script>
    /**
     * Système de Notifications - Mindus Forge
     * Gère l'affichage et les interactions avec les notifications
     */
    const NotificationSystem = {
        // Configuration
        config: {
            apiBase: '/api/notifications',
            pollingInterval: 30000, // 30 secondes
            maxNotifications: 50,
            limit: 20
        },
        
        // État
        state: {
            notifications: [],
            unreadCount: 0,
            offset: 0,
            hasMore: false,
            isLoading: false,
            isOpen: false
        },
        
        // Éléments DOM
        elements: {},
        
        /**
         * Initialise le système de notifications
         */
        init() {
            // Récupérer les éléments DOM
            this.elements = {
                panel: document.getElementById('notifications-panel'),
                overlay: document.getElementById('notifications-overlay'),
                list: document.getElementById('notifications-list'),
                badge: document.getElementById('notif-badge-header'),
                closeBtn: document.getElementById('close-notifications-btn'),
                markAllReadBtn: document.getElementById('mark-all-read-btn'),
                loadMoreBtn: document.getElementById('load-more-btn'),
                deleteAllBtn: document.getElementById('delete-all-btn'),
                bellIcon: document.querySelector('[data-notif-bell]') || document.querySelector('#notification-bell')
            };
            
            // Si le panneau n'existe pas, ne pas continuer
            if (!this.elements.panel) {
                console.warn('⚠️ Panneau de notifications non trouvé');
                return;
            }
            
            // Configurer les écouteurs d'événements
            this.setupEventListeners();
            
            // Charger les notifications initiales
            this.loadNotifications();
            
            // Démarrer le polling
            this.startPolling();
            
            // Mettre à jour le badge de la navbar
            this.updateNavbarBadge();
            
            console.log('🔔 Système de notifications initialisé');
        },
        
        /**
         * Configure les écouteurs d'événements
         */
        setupEventListeners() {
            // Ouverture via l'icône cloche
            if (this.elements.bellIcon) {
                this.elements.bellIcon.addEventListener('click', (e) => {
                    e.stopPropagation();
                    this.togglePanel();
                });
            }
            
            // Fermeture via le bouton X
            if (this.elements.closeBtn) {
                this.elements.closeBtn.addEventListener('click', () => {
                    this.closePanel();
                });
            }
            
            // Fermeture via le clic sur l'overlay
            if (this.elements.overlay) {
                this.elements.overlay.addEventListener('click', () => {
                    this.closePanel();
                });
            }
            
            // Fermeture avec la touche Échap
            document.addEventListener('keydown', (e) => {
                if (e.key === 'Escape' && this.state.isOpen) {
                    this.closePanel();
                }
            });
            
            // Marquer toutes comme lues
            if (this.elements.markAllReadBtn) {
                this.elements.markAllReadBtn.addEventListener('click', () => {
                    this.markAllAsRead();
                });
            }
            
            // Charger plus
            if (this.elements.loadMoreBtn) {
                this.elements.loadMoreBtn.addEventListener('click', () => {
                    this.loadMoreNotifications();
                });
            }
            
            // Supprimer toutes
            if (this.elements.deleteAllBtn) {
                this.elements.deleteAllBtn.addEventListener('click', () => {
                    this.deleteAllNotifications();
                });
            }
        },
        
        /**
         * Ouvre ou ferme le panneau
         */
        togglePanel() {
            if (this.state.isOpen) {
                this.closePanel();
            } else {
                this.openPanel();
            }
        },
        
        /**
         * Ouvre le panneau
         */
        openPanel() {
            this.state.isOpen = true;
            this.elements.panel.classList.add('active');
            this.elements.overlay.classList.add('active');
            document.body.style.overflow = 'hidden';
            
            // Marquer les notifications comme lues lors de l'ouverture
            if (this.state.unreadCount > 0) {
                this.markAllAsRead();
            }
        },
        
        /**
         * Ferme le panneau
         */
        closePanel() {
            this.state.isOpen = false;
            this.elements.panel.classList.remove('active');
            this.elements.overlay.classList.remove('active');
            document.body.style.overflow = '';
        },
        
        /**
         * Charge les notifications depuis l'API
         */
        async loadNotifications(reset = true) {
            if (this.state.isLoading) return;
            
            this.state.isLoading = true;
            
            if (reset) {
                this.state.offset = 0;
                this.state.notifications = [];
                this.showLoading();
            }
            
            try {
                const url = `${this.config.apiBase}?limit=${this.config.limit}&offset=${this.state.offset}`;
                const response = await fetch(url);
                const data = await response.json();
                
                if (data.success) {
                    if (reset) {
                        this.state.notifications = data.notifications;
                    } else {
                        this.state.notifications = [...this.state.notifications, ...data.notifications];
                    }
                    
                    this.state.hasMore = data.pagination.has_more;
                    this.state.offset += data.notifications.length;
                    
                    this.renderNotifications();
                    this.updateBadge();
                    
                    // Mettre à jour le badge de la navbar
                    this.updateNavbarBadge();
                } else {
                    console.error('Erreur lors du chargement des notifications:', data.error);
                    this.showError('Impossible de charger les notifications');
                }
            } catch (error) {
                console.error('Erreur réseau:', error);
                this.showError('Erreur réseau, veuillez réessayer');
            } finally {
                this.state.isLoading = false;
            }
        },
        
        /**
         * Charge plus de notifications (pagination)
         */
        loadMoreNotifications() {
            if (this.state.hasMore && !this.state.isLoading) {
                this.loadNotifications(false);
            }
        },
        
        /**
         * Récupère le nombre de notifications non lues
         */
        async fetchUnreadCount() {
            try {
                const response = await fetch(`${this.config.apiBase}/unread-count`);
                const data = await response.json();
                
                if (data.success) {
                    this.state.unreadCount = data.count;
                    this.updateBadge();
                    this.updateNavbarBadge();
                }
            } catch (error) {
                console.error('Erreur lors de la récupération du compteur:', error);
            }
        },
        
        /**
         * Marque une notification comme lue
         */
        async markAsRead(notificationId) {
            try {
                const response = await fetch(`${this.config.apiBase}/${notificationId}/read`, {
                    method: 'PUT'
                });
                const data = await response.json();
                
                if (data.success) {
                    // Mettre à jour l'état local
                    const notif = this.state.notifications.find(n => n.id === notificationId);
                    if (notif) {
                        notif.is_read = true;
                    }
                    
                    this.state.unreadCount = data.unread_count;
                    this.renderNotifications();
                    this.updateBadge();
                    this.updateNavbarBadge();
                }
            } catch (error) {
                console.error('Erreur lors du marquage de la notification:', error);
            }
        },
        
        /**
         * Marque toutes les notifications comme lues
         */
        async markAllAsRead() {
            try {
                const response = await fetch(`${this.config.apiBase}/read-all`, {
                    method: 'PUT'
                });
                const data = await response.json();
                
                if (data.success) {
                    // Mettre à jour l'état local
                    this.state.notifications.forEach(n => n.is_read = true);
                    this.state.unreadCount = 0;
                    
                    this.renderNotifications();
                    this.updateBadge();
                    this.updateNavbarBadge();
                }
            } catch (error) {
                console.error('Erreur lors du marquage de toutes les notifications:', error);
            }
        },
        
        /**
         * Supprime une notification
         */
        async deleteNotification(notificationId) {
            if (!confirm('Supprimer cette notification ?')) return;
            
            try {
                const response = await fetch(`${this.config.apiBase}/${notificationId}`, {
                    method: 'DELETE'
                });
                const data = await response.json();
                
                if (data.success) {
                    // Supprimer de l'état local
                    this.state.notifications = this.state.notifications.filter(n => n.id !== notificationId);
                    this.state.unreadCount = data.unread_count;
                    
                    this.renderNotifications();
                    this.updateBadge();
                    this.updateNavbarBadge();
                }
            } catch (error) {
                console.error('Erreur lors de la suppression de la notification:', error);
            }
        },
        
        /**
         * Supprime toutes les notifications
         */
        async deleteAllNotifications() {
            if (!confirm('Supprimer toutes les notifications ? Cette action est irréversible.')) return;
            
            try {
                const response = await fetch(`${this.config.apiBase}/delete-all`, {
                    method: 'DELETE'
                });
                const data = await response.json();
                
                if (data.success) {
                    this.state.notifications = [];
                    this.state.unreadCount = 0;
                    
                    this.renderNotifications();
                    this.updateBadge();
                    this.updateNavbarBadge();
                }
            } catch (error) {
                console.error('Erreur lors de la suppression de toutes les notifications:', error);
            }
        },
        
        /**
         * Affiche les notifications dans le panneau
         */
        renderNotifications() {
            const list = this.elements.list;
            
            if (this.state.notifications.length === 0) {
                list.innerHTML = `
                    <div class="notif-empty">
                        <i data-lucide="bell-off" class="w-12 h-12"></i>
                        <p>Aucune notification</p>
                        <p class="sub">Vous serez informé des événements importants ici.</p>
                    </div>
                `;
            } else {
                list.innerHTML = this.state.notifications.map(notif => {
                    const iconType = this.getIconType(notif.type);
                    const isUnread = !notif.is_read;
                    
                    return `
                        <div class="notif-item ${isUnread ? 'unread' : ''}" data-id="${notif.id}">
                            <div class="notif-icon ${iconType}">
                                <i data-lucide="${this.getIconName(notif.type)}" class="w-5 h-5"></i>
                            </div>
                            <div class="notif-content" onclick="NotificationSystem.onNotificationClick(${notif.id})">
                                <div class="notif-title">${this.escapeHtml(notif.title)}</div>
                                <div class="notif-message">${this.escapeHtml(notif.message)}</div>
                                <div class="notif-time">${notif.time_ago || 'Récemment'}</div>
                            </div>
                            <div class="notif-actions">
                                ${!isUnread ? `
                                    <button class="notif-action-icon read" onclick="NotificationSystem.markAsRead(${notif.id})" title="Marquer comme non lue">
                                        <i data-lucide="circle" class="w-3 h-3"></i>
                                    </button>
                                ` : `
                                    <button class="notif-action-icon read" onclick="NotificationSystem.markAsRead(${notif.id})" title="Marquer comme lue">
                                        <i data-lucide="check-circle" class="w-4 h-4"></i>
                                    </button>
                                `}
                                <button class="notif-action-icon delete" onclick="NotificationSystem.deleteNotification(${notif.id})" title="Supprimer">
                                    <i data-lucide="x" class="w-4 h-4"></i>
                                </button>
                            </div>
                        </div>
                    `;
                }).join('');
                
                // Afficher le bouton "Voir plus" si nécessaire
                if (this.state.hasMore) {
                    this.elements.loadMoreBtn.classList.remove('hidden');
                } else {
                    this.elements.loadMoreBtn.classList.add('hidden');
                }
            }
            
            // Mettre à jour le badge du header
            this.updateBadge();
            
            // Réinitialiser les icônes Lucide
            setTimeout(() => {
                if (window.lucide) lucide.createIcons();
            }, 50);
        },
        
        /**
         * Met à jour le badge de notifications
         */
        updateBadge() {
            const count = this.state.unreadCount || this.state.notifications.filter(n => !n.is_read).length;
            const badge = this.elements.badge;
            
            if (badge) {
                badge.textContent = count > 0 ? count : '0';
                badge.style.display = count > 0 ? 'inline-flex' : 'inline-flex';
            }
        },
        
        /**
         * Met à jour le badge dans la navbar principale
         */
        updateNavbarBadge() {
            const navbarBadge = document.querySelector('#notification-count');
            if (navbarBadge) {
                const count = this.state.unreadCount || this.state.notifications.filter(n => !n.is_read).length;
                navbarBadge.textContent = count > 0 ? count : '0';
                navbarBadge.style.display = count > 0 ? 'inline-flex' : 'none';
            }
        },
        
        /**
         * Affiche l'état de chargement
         */
        showLoading() {
            this.elements.list.innerHTML = `
                <div class="notif-loading">
                    <div class="loading-spinner"></div>
                    <p>Chargement des notifications...</p>
                </div>
            `;
        },
        
        /**
         * Affiche un message d'erreur
         */
        showError(message) {
            this.elements.list.innerHTML = `
                <div class="notif-empty">
                    <i data-lucide="alert-circle" class="w-12 h-12 text-red-400"></i>
                    <p class="text-red-500">${this.escapeHtml(message)}</p>
                </div>
            `;
            setTimeout(() => {
                if (window.lucide) lucide.createIcons();
            }, 50);
        },
        
        /**
         * Démarre le polling pour les nouvelles notifications
         */
        startPolling() {
            // Vérifier les nouvelles notifications toutes les X secondes
            setInterval(() => {
                this.fetchUnreadCount();
            }, this.config.pollingInterval);
        },
        
        /**
         * Gère le clic sur une notification
         */
        onNotificationClick(notificationId) {
            const notif = this.state.notifications.find(n => n.id === notificationId);
            
            if (notif) {
                // Marquer comme lue si ce n'est pas déjà fait
                if (!notif.is_read) {
                    this.markAsRead(notificationId);
                }
                
                // Fermer le panneau
                this.closePanel();
                
                // Rediriger si un lien existe
                if (notif.link) {
                    window.location.href = notif.link;
                }
            }
        },
        
        /**
         * Retourne le type d'icône en fonction du type de notification
         */
        getIconType(type) {
            const types = {
                'forge_success': 'success',
                'forge_failed': 'error',
                'new_contact_message': 'info',
                'system': 'system',
                'chat_message': 'info'
            };
            return types[type] || 'system';
        },
        
        /**
         * Retourne le nom de l'icône Lucide en fonction du type
         */
        getIconName(type) {
            const icons = {
                'forge_success': 'check-circle',
                'forge_failed': 'alert-circle',
                'new_contact_message': 'mail',
                'system': 'bell',
                'chat_message': 'message-circle'
            };
            return icons[type] || 'bell';
        },
        
        /**
         * Échappe les caractères HTML pour éviter les injections XSS
         */
        escapeHtml(text) {
            if (!text) return '';
            const div = document.createElement('div');
            div.textContent = text;
            return div.innerHTML;
        }
    };
    
    // ============================================================
    // INITIALISATION AUTOMATIQUE
    // ============================================================
    
    // Initialiser le système quand le DOM est prêt
    document.addEventListener('DOMContentLoaded', () => {
        // Attendre un peu que tous les éléments soient chargés
        setTimeout(() => {
            NotificationSystem.init();
        }, 100);
    });
    
    // Exposer le système globalement pour l'utiliser depuis d'autres scripts
    window.NotificationSystem = NotificationSystem;
</script>
