// The href of the left-menu "My music" link, e.g. "/audios79176324".
// An `execute_script` body: a fallback oracle for the logged-in user's own id when
// `window.vk.id` is not set and no --owner-id was passed.
var link = document.querySelector('a[href^="/audios"]');
return link ? link.getAttribute("href") : null;
