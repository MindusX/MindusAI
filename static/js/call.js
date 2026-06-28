<!-- Structure de l'interface d'appel -->
<div id="callContainer" class="hidden">
    <!-- Fenêtre vidéo -->
    <div id="videoContainer">
        <video id="remoteVideo" autoplay playsinline></video>
        <video id="localVideo" autoplay playsinline muted></video>
    </div>

    <!-- Informations de l'appel -->
    <div id="callInfo">
        <span id="callerName">Appel avec John Doe</span>
        <span id="callDuration">00:00</span>
        <span id="callStatus">En cours...</span>
    </div>

    <!-- Contrôles de l'appel -->
    <div id="callControls">
        <button id="btnMicro" class="active" title="Micro">
            <i class="fas fa-microphone"></i>
        </button>
        <button id="btnVideo" class="active" title="Caméra">
            <i class="fas fa-video"></i>
        </button>
        <button id="btnSpeaker" class="active" title="Haut-parleur">
            <i class="fas fa-volume-up"></i>
        </button>
        <button id="btnEndCall" class="danger" title="Raccrocher">
            <i class="fas fa-phone-slash"></i>
        </button>
    </div>
</div>
