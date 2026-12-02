'use strict';

(() => {
  const narrow = window.matchMedia('(max-width: 780px)');
  const navigation = document.getElementById('topicNavigation');
  const openButton = document.getElementById('openTopicNav');
  const closeButton = document.getElementById('closeTopicNav');

  function closeNavigation(focusTarget = openButton) {
    if (!document.body.classList.contains('topic-navigation-open')) return;
    document.body.classList.remove('topic-navigation-open');
    openButton.setAttribute('aria-expanded', 'false');
    focusTarget.focus({preventScroll: true});
  }

  openButton.addEventListener('click', () => {
    if (!narrow.matches) return;
    document.body.classList.add('topic-navigation-open');
    openButton.setAttribute('aria-expanded', 'true');
    closeButton.focus();
  });
  closeButton.addEventListener('click', () => closeNavigation());
  navigation.addEventListener('keydown', event => {
    if (event.key !== 'Escape' || !narrow.matches) return;
    event.preventDefault();
    closeNavigation();
  });

  // Return to the chat before a settings dialog records its focus-return target.
  navigation.addEventListener('click', event => {
    if (event.target.closest('footer button')) closeNavigation();
  }, true);

  narrow.addEventListener('change', () => {
    if (!narrow.matches) {
      if (document.body.classList.contains('topic-navigation-open')) {
        closeNavigation(document.getElementById('new'));
      }
    } else if (navigation.contains(document.activeElement)) {
      openButton.focus({preventScroll: true});
    }
  });

  window.closeTopicNavigation = () => closeNavigation(document.getElementById('title'));
})();
