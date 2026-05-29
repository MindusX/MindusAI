// Mindus Forge - Page d'accueil JavaScript
// Initialisation des icônes Lucide
function initLucide() {
  if (window.lucide) {
    lucide.createIcons();
  }
}

// Gestion du menu mobile
function initMobileMenu() {
  const menuBtn = document.getElementById('mobile-menu-btn');
  const mobileMenu = document.getElementById('mobile-menu');
  const menuIcon = document.getElementById('menu-icon');
  
  if (menuBtn && mobileMenu) {
    menuBtn.addEventListener('click', function() {
      const isHidden = mobileMenu.classList.contains('hidden');
      mobileMenu.classList.toggle('hidden');
      if (menuIcon) {
        menuIcon.setAttribute('data-lucide', isHidden ? 'x' : 'menu');
        initLucide();
      }
    });
  }
}

// Gestion de la navigation scroll
function initNavScroll() {
  const nav = document.getElementById('mainNav');
  window.addEventListener('scroll', function() {
    if (window.scrollY > 10) {
      nav.classList.add('scrolled');
    } else {
      nav.classList.remove('scrolled');
    }
  });
}

// Gestion des FAQ (accordéon)
function initFaq() {
  const faqQuestions = document.querySelectorAll('.faq-question');
  
  faqQuestions.forEach(question => {
    question.addEventListener('click', function() {
      const index = this.getAttribute('data-index');
      const answer = document.querySelector(`.faq-answer[data-index="${index}"]`);
      
      if (answer) {
        answer.classList.toggle('hidden');
      }
    });
  });
}

// Smooth scroll pour les ancres
function initSmoothScroll() {
  document.querySelectorAll('a[href^="#"]').forEach(anchor => {
    anchor.addEventListener('click', function(e) {
      const href = this.getAttribute('href');
      if (href && href !== '#') {
        e.preventDefault();
        const targetId = href.substring(1);
        const targetElement = document.getElementById(targetId);
        if (targetElement) {
          targetElement.scrollIntoView({ behavior: 'smooth' });
        }
      }
    });
  });
}

// Initialisation au chargement du DOM
document.addEventListener('DOMContentLoaded', function() {
  initLucide();
  initMobileMenu();
  initNavScroll();
  initFaq();
  initSmoothScroll();
});

// Réinitialisation des icônes après les chargements asynchrones
window.addEventListener('load', function() {
  initLucide();
  setTimeout(initLucide, 100);
  setTimeout(initLucide, 300);
  setTimeout(initLucide, 500);
});
