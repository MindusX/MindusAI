/**
 * Serveur de signalisation WebSocket pour les appels audio/vidéo Mindus Forge
 * Version : 1.0.0
 * 
 * Ce serveur permet l'échange de messages SDP (offre/réponse) et ICE candidates
 * entre les pairs pour établir une connexion WebRTC peer-to-peer.
 * 
 * Architecture simplifiée : Un room = un appel entre 2 utilisateurs.
 * 
 * Déploiement recommandé : Render.com, Railway, ou VPS (Node.js 18+)
 * Port par défaut : 3000 (configurable via PORT)
 * URL d'exemple : wss://mindushub.onrender.com/signaling
 */

const WebSocket = require('ws');
const http = require('http');
const url = require('url');
const crypto = require('crypto');

// ============================================================
// CONFIGURATION
// ============================================================

const PORT = process.env.PORT || 3000;
const SIGNALING_PATH = '/signaling';  // Chemin WebSocket
const HEARTBEAT_INTERVAL = 30000;      // 30 secondes
const CLEANUP_INTERVAL = 60000;        // 1 minute
const ROOM_TIMEOUT = 300000;            // 5 minutes (sans activité)

// ============================================================
// ÉTAT DU SERVEUR
// ============================================================

// rooms = {
//   "room_name": {
//     "clients": [ws1, ws2],  // Max 2 clients par room
//     "created_at": timestamp,
//     "last_activity": timestamp,
//     "participants": { "user_id_1": ws, "user_id_2": ws },
//     "call_status": "ringing" | "active" | "ended"
//   }
// }
const rooms = new Map();

// Map pour suivre les clients (userId -> roomName)
const userRooms = new Map();

// ============================================================
// SERVEUR HTTP / WEBSOCKET
// ============================================================

// Créer un serveur HTTP pour les health checks
const server = http.createServer((req, res) => {
  // Health check pour les services de monitoring (Render, etc.)
  if (req.url === '/health' || req.url === '/ping') {
    res.writeHead(200, { 'Content-Type': 'application/json' });
    res.end(JSON.stringify({
      status: 'healthy',
      rooms: rooms.size,
      clients: userRooms.size,
      timestamp: new Date().toISOString()
    }));
    return;
  }

  // Informations sur le serveur
  if (req.url === '/info') {
    res.writeHead(200, { 'Content-Type': 'application/json' });
    res.end(JSON.stringify({
      service: 'Mindus Forge Signaling Server',
      version: '1.0.0',
      total_rooms: rooms.size,
      connected_clients: userRooms.size,
      uptime: process.uptime()
    }));
    return;
  }

  res.writeHead(404, { 'Content-Type': 'text/plain' });
  res.end('Signaling Server - WebSocket only');
});

// Créer le serveur WebSocket sur le chemin /signaling
const wss = new WebSocket.Server({
  server,
  path: SIGNALING_PATH,
  // Gestion des connexions
  verifyClient: (info) => {
    // Optionnel : vérifier un token d'authentification
    // Le token peut être passé en paramètre query ?token=xxx
    // Pour l'instant, on accepte toutes les connexions
    // La sécurité est gérée au niveau du token JWT passé par le client
    return true;
  }
});

// ============================================================
// LOGGING
// ============================================================

const log = {
  info: (...args) => console.log(`[INFO] ${new Date().toISOString()}`, ...args),
  error: (...args) => console.error(`[ERROR] ${new Date().toISOString()}`, ...args),
  warn: (...args) => console.warn(`[WARN] ${new Date().toISOString()}`, ...args),
  debug: (...args) => {
    if (process.env.DEBUG === 'true') {
      console.debug(`[DEBUG] ${new Date().toISOString()}`, ...args);
    }
  }
};

// ============================================================
# FONCTIONS UTILITAIRES
# ============================================================

/**
 * Génère un identifiant de room unique
 */
function generateRoomName() {
  return `room_${crypto.randomBytes(8).toString('hex')}`;
}

/**
 * Nettoie une room si elle est vide ou expirée
 */
function cleanupRoom(roomName) {
  const room = rooms.get(roomName);
  if (!room) return false;

  const now = Date.now();

  // Supprimer si la room est vide
  if (room.clients.length === 0) {
    rooms.delete(roomName);
    log.info(`🧹 Room ${roomName} supprimée (vide)`);
    return true;
  }

  // Supprimer si la room a expiré (inactive depuis trop longtemps)
  if (room.call_status !== 'active' && (now - room.last_activity) > ROOM_TIMEOUT) {
    // Notifier les clients restants
    room.clients.forEach(client => {
      if (client.readyState === WebSocket.OPEN) {
        sendToClient(client, {
          type: 'error',
          message: 'Call expired due to inactivity',
          code: 'SESSION_TIMEOUT'
        });
        client.close(1000, 'Session expired');
      }
    });
    rooms.delete(roomName);
    log.info(`🧹 Room ${roomName} supprimée (expirée)`);
    return true;
  }

  return false;
}

/**
 * Envoie un message à un client
 */
function sendToClient(client, payload) {
  if (client.readyState === WebSocket.OPEN) {
    try {
      client.send(JSON.stringify(payload));
    } catch (error) {
      log.error(`Erreur d'envoi au client: ${error.message}`);
    }
  }
}

/**
 * Envoie un message à tous les clients d'une room (sauf l'expéditeur)
 */
function broadcastToRoom(roomName, sender, payload) {
  const room = rooms.get(roomName);
  if (!room) return;

  room.clients.forEach(client => {
    if (client !== sender && client.readyState === WebSocket.OPEN) {
      sendToClient(client, payload);
    }
  });
}

/**
 * Envoie un message à tous les clients d'une room (incluant l'expéditeur)
 */
function broadcastToAllInRoom(roomName, payload) {
  const room = rooms.get(roomName);
  if (!room) return;

  room.clients.forEach(client => {
    if (client.readyState === WebSocket.OPEN) {
      sendToClient(client, payload);
    }
  });
}

// ============================================================
# GESTION DES CLIENTS
# ============================================================

wss.on('connection', (ws, req) => {
  // Récupérer les paramètres de la requête
  const query = url.parse(req.url, true).query;
  const userId = query.userId;
  const roomName = query.room || null;
  
  // Stocker les informations du client
  ws.userId = userId;
  ws.roomName = null;
  ws.isAlive = true;
  ws.connectedAt = Date.now();

  log.info(`🔌 Nouvelle connexion WebSocket (userId: ${userId || 'anonymous'})`);

  // Si un room est spécifié, le rejoindre automatiquement
  if (roomName && userId) {
    joinRoom(ws, roomName, userId);
  }

  // Heartbeat - pong pour maintenir la connexion
  ws.on('pong', () => {
    ws.isAlive = true;
  });

  // Gestion des messages
  ws.on('message', (message) => {
    try {
      const data = JSON.parse(message);
      handleMessage(ws, data);
    } catch (error) {
      log.error(`Erreur de parsing: ${error.message}`);
      sendToClient(ws, {
        type: 'error',
        message: 'Invalid message format',
        code: 'INVALID_FORMAT'
      });
    }
  });

  // Gestion de la déconnexion
  ws.on('close', (code, reason) => {
    handleDisconnect(ws, code, reason);
  });

  // Gestion des erreurs
  ws.on('error', (error) => {
    log.error(`Erreur WebSocket: ${error.message}`);
  });
});

// ============================================================
# GESTION DES MESSAGES
# ============================================================

function handleMessage(ws, data) {
  const { type, roomName, payload } = data;

  log.debug(`📨 Message reçu: ${type} (room: ${roomName})`);

  switch (type) {
    case 'join':
      handleJoin(ws, roomName, payload);
      break;

    case 'offer':
      handleOffer(ws, roomName, payload);
      break;

    case 'answer':
      handleAnswer(ws, roomName, payload);
      break;

    case 'candidate':
      handleCandidate(ws, roomName, payload);
      break;

    case 'leave':
      handleLeave(ws);
      break;

    case 'ping':
      sendToClient(ws, { type: 'pong', timestamp: Date.now() });
      break;

    case 'user_info':
      // Mettre à jour les informations utilisateur
      if (payload && payload.userId) {
        ws.userId = payload.userId;
        log.info(`🆔 Client identifié: ${ws.userId}`);
        sendToClient(ws, {
          type: 'user_info_ack',
          success: true,
          userId: ws.userId
        });
      }
      break;

    default:
      log.warn(`⚠️ Type de message inconnu: ${type}`);
      sendToClient(ws, {
        type: 'error',
        message: `Unknown message type: ${type}`,
        code: 'UNKNOWN_TYPE'
      });
  }
}

// ============================================================
# GESTION DES ROOMS
# ============================================================

function joinRoom(ws, roomName, payload = {}) {
  const userId = ws.userId;

  if (!userId) {
    sendToClient(ws, {
      type: 'error',
      message: 'User ID required to join a room',
      code: 'USER_ID_REQUIRED'
    });
    return;
  }

  // Si l'utilisateur est déjà dans une room, le faire quitter d'abord
  if (ws.roomName) {
    leaveRoom(ws, false); // ne pas notifier les autres
  }

  // Créer la room si elle n'existe pas
  if (!rooms.has(roomName)) {
    rooms.set(roomName, {
      clients: [],
      participants: new Map(),
      created_at: Date.now(),
      last_activity: Date.now(),
      call_status: 'ringing',
      call_type: payload.callType || 'video'
    });
    log.info(`🏠 Room ${roomName} créée`);
  }

  const room = rooms.get(roomName);

  // Vérifier la capacité de la room (max 2 clients)
  if (room.clients.length >= 2) {
    sendToClient(ws, {
      type: 'error',
      message: 'Room is full',
      code: 'ROOM_FULL'
    });
    return;
  }

  // Si l'utilisateur est déjà dans la room, ne pas l'ajouter deux fois
  if (room.participants.has(userId)) {
    sendToClient(ws, {
      type: 'error',
      message: 'Already in room',
      code: 'ALREADY_IN_ROOM'
    });
    return;
  }

  // Ajouter le client à la room
  room.clients.push(ws);
  room.participants.set(userId, ws);
  room.last_activity = Date.now();

  ws.roomName = roomName;
  userRooms.set(userId, roomName);

  // Obtenir le nom de l'utilisateur depuis le payload
  const userName = payload.userName || 'Utilisateur';
  const userAvatar = payload.userAvatar || null;

  // Informer le client qu'il a rejoint la room
  const isFirstInRoom = room.clients.length === 1;

  sendToClient(ws, {
    type: 'joined',
    roomName: roomName,
    isFirst: isFirstInRoom,
    participants: Array.from(room.participants.keys()),
    callType: room.call_type,
    message: isFirstInRoom
      ? 'Vous êtes le premier dans la room. En attente du second participant...'
      : 'Vous avez rejoint la room !'
  });

  // Si la room a 2 participants, informer tout le monde que l'appel peut commencer
  if (room.clients.length === 2) {
    const participants = Array.from(room.participants.entries());
    broadcastToAllInRoom(roomName, {
      type: 'ready',
      message: 'Les deux participants sont connectés !',
      participants: participants.map(([id, client]) => ({
        userId: id,
        isSelf: false
      })),
      callType: room.call_type
    });

    // Marquer l'appel comme actif
    room.call_status = 'active';

    // Notifier le backend que l'appel a commencé (optionnel)
    // fetch(`https://mindushub.onrender.com/api/calls/${roomName}/started`, ...)
  }

  log.info(`✅ User ${userId} a rejoint la room ${roomName} (${room.clients.length}/2)`);
}

function leaveRoom(ws, notify = true) {
  const roomName = ws.roomName;
  const userId = ws.userId;

  if (!roomName || !rooms.has(roomName)) {
    if (ws.roomName) {
      ws.roomName = null;
    }
    if (userId) {
      userRooms.delete(userId);
    }
    return;
  }

  const room = rooms.get(roomName);

  // Retirer le client de la room
  room.clients = room.clients.filter(client => client !== ws);
  if (userId) {
    room.participants.delete(userId);
    userRooms.delete(userId);
  }

  // Notifier les autres participants
  if (notify) {
    broadcastToRoom(roomName, ws, {
      type: 'user_left',
      userId: userId || 'unknown',
      message: `L'utilisateur ${userId || 'inconnu'} a quitté l'appel`
    });
  }

  ws.roomName = null;
  room.last_activity = Date.now();

  // Marquer l'appel comme terminé s'il n'y a plus de participants
  if (room.clients.length === 0) {
    room.call_status = 'ended';
    // Nettoyer la room après un délai
    setTimeout(() => {
      cleanupRoom(roomName);
    }, 5000);
  }

  log.info(`👋 User ${userId || 'inconnu'} a quitté la room ${roomName}`);
}

// ============================================================
# GESTION DES MESSAGES WEBCALL
# ============================================================

function handleJoin(ws, roomName, payload = {}) {
  if (!roomName) {
    sendToClient(ws, {
      type: 'error',
      message: 'Room name required',
      code: 'ROOM_REQUIRED'
    });
    return;
  }
  joinRoom(ws, roomName, payload);
}

function handleOffer(ws, roomName, payload = {}) {
  const userId = ws.userId;

  if (!roomName || !rooms.has(roomName)) {
    sendToClient(ws, {
      type: 'error',
      message: 'Room not found',
      code: 'ROOM_NOT_FOUND'
    });
    return;
  }

  const room = rooms.get(roomName);

  // Vérifier que l'utilisateur est dans la room
  if (!room.participants.has(userId)) {
    sendToClient(ws, {
      type: 'error',
      message: 'You are not in this room',
      code: 'NOT_IN_ROOM'
    });
    return;
  }

  room.last_activity = Date.now();

  // Transmettre l'offre à l'autre participant
  broadcastToRoom(roomName, ws, {
    type: 'offer',
    userId: userId,
    sdp: payload.sdp,
    callType: payload.callType || room.call_type
  });

  log.info(`📤 Offre transmise: ${userId} -> room ${roomName}`);
}

function handleAnswer(ws, roomName, payload = {}) {
  const userId = ws.userId;

  if (!roomName || !rooms.has(roomName)) {
    sendToClient(ws, {
      type: 'error',
      message: 'Room not found',
      code: 'ROOM_NOT_FOUND'
    });
    return;
  }

  const room = rooms.get(roomName);

  if (!room.participants.has(userId)) {
    sendToClient(ws, {
      type: 'error',
      message: 'You are not in this room',
      code: 'NOT_IN_ROOM'
    });
    return;
  }

  room.last_activity = Date.now();

  // Transmettre la réponse à l'autre participant
  broadcastToRoom(roomName, ws, {
    type: 'answer',
    userId: userId,
    sdp: payload.sdp
  });

  // Marquer l'appel comme actif
  room.call_status = 'active';

  log.info(`📤 Réponse transmise: ${userId} -> room ${roomName}`);
}

function handleCandidate(ws, roomName, payload = {}) {
  const userId = ws.userId;

  if (!roomName || !rooms.has(roomName)) {
    sendToClient(ws, {
      type: 'error',
      message: 'Room not found',
      code: 'ROOM_NOT_FOUND'
    });
    return;
  }

  const room = rooms.get(roomName);

  if (!room.participants.has(userId)) {
    sendToClient(ws, {
      type: 'error',
      message: 'You are not in this room',
      code: 'NOT_IN_ROOM'
    });
    return;
  }

  room.last_activity = Date.now();

  // Transmettre le candidat ICE à l'autre participant
  broadcastToRoom(roomName, ws, {
    type: 'candidate',
    userId: userId,
    candidate: payload.candidate
  });

  log.debug(`📤 Candidat ICE transmis: ${userId} -> room ${roomName}`);
}

function handleLeave(ws) {
  leaveRoom(ws);
}

// ============================================================
# GESTION DES DÉCONNEXIONS
# ============================================================

function handleDisconnect(ws, code, reason) {
  const userId = ws.userId;
  const roomName = ws.roomName;

  log.info(`🔌 Déconnexion (userId: ${userId || 'anonymous'}, code: ${code})`);

  if (roomName && rooms.has(roomName)) {
    // Informer les autres participants
    broadcastToRoom(roomName, ws, {
      type: 'user_disconnected',
      userId: userId || 'unknown',
      message: `L'utilisateur ${userId || 'inconnu'} s'est déconnecté`
    });

    // Retirer le client de la room
    const room = rooms.get(roomName);
    room.clients = room.clients.filter(client => client !== ws);
    if (userId) {
      room.participants.delete(userId);
      userRooms.delete(userId);
    }
    room.last_activity = Date.now();

    // Si la room est vide, la nettoyer
    if (room.clients.length === 0) {
      room.call_status = 'ended';
      setTimeout(() => {
        cleanupRoom(roomName);
      }, 5000);
    }
  }

  if (userId) {
    userRooms.delete(userId);
  }
  ws.roomName = null;
}

// ============================================================
# MAINTENANCE ET NETTOYAGE
# ============================================================

// Ping régulier pour garder les connexions actives
setInterval(() => {
  wss.clients.forEach((ws) => {
    if (!ws.isAlive) {
      log.info(`💀 Client mort, fermeture de la connexion`);
      ws.terminate();
      return;
    }
    ws.isAlive = false;
    ws.ping(() => {});
  });
}, HEARTBEAT_INTERVAL);

// Nettoyage des rooms expirées
setInterval(() => {
  const now = Date.now();
  let cleaned = 0;

  for (const [roomName, room] of rooms.entries()) {
    // Supprimer les rooms vides
    if (room.clients.length === 0) {
      rooms.delete(roomName);
      cleaned++;
      continue;
    }

    // Supprimer les rooms expirées
    if ((now - room.last_activity) > ROOM_TIMEOUT && room.call_status !== 'active') {
      // Notifier les clients
      room.clients.forEach(client => {
        if (client.readyState === WebSocket.OPEN) {
          sendToClient(client, {
            type: 'room_expired',
            message: 'The session has expired due to inactivity',
            code: 'SESSION_TIMEOUT'
          });
          client.close(1000, 'Session expired');
        }
      });
      rooms.delete(roomName);
      cleaned++;
    }
  }

  if (cleaned > 0) {
    log.info(`🧹 ${cleaned} rooms nettoyées`);
  }
}, CLEANUP_INTERVAL);

// ============================================================
# DÉMARRAGE DU SERVEUR
# ============================================================

server.listen(PORT, '0.0.0.0', () => {
  log.info('='.repeat(60));
  log.info('🚀 MINDUS FORGE - SIGNALING SERVER');
  log.info('='.repeat(60));
  log.info(`📡 WebSocket endpoint: ws://localhost:${PORT}${SIGNALING_PATH}`);
  log.info(`📡 WebSocket endpoint: wss://mindushub.onrender.com${SIGNALING_PATH}`);
  log.info(`🔍 Health check: http://localhost:${PORT}/health`);
  log.info(`📊 Info: http://localhost:${PORT}/info`);
  log.info(`📋 Room timeout: ${ROOM_TIMEOUT / 1000}s`);
  log.info(`💓 Heartbeat interval: ${HEARTBEAT_INTERVAL / 1000}s`);
  log.info(`🧹 Cleanup interval: ${CLEANUP_INTERVAL / 1000}s`);
  log.info(`📦 Rooms: ${rooms.size}`);
  log.info('='.repeat(60));
  log.info('✅ Signaling Server prêt à accepter les connexions !');
});

// Gestion des erreurs non capturées
process.on('uncaughtException', (error) => {
  log.error(`💥 Uncaught Exception: ${error.message}`);
  log.error(error.stack);
});

process.on('unhandledRejection', (reason, promise) => {
  log.error(`💥 Unhandled Rejection at: ${promise}`);
  log.error(`Reason: ${reason}`);
});

// Arrêt gracieux
process.on('SIGTERM', () => {
  log.info('🛑 SIGTERM reçu, arrêt du serveur...');
  wss.close(() => {
    server.close(() => {
      log.info('✅ Serveur arrêté proprement');
      process.exit(0);
    });
  });
});

process.on('SIGINT', () => {
  log.info('🛑 SIGINT reçu, arrêt du serveur...');
  wss.close(() => {
    server.close(() => {
      log.info('✅ Serveur arrêté proprement');
      process.exit(0);
    });
  });
});
