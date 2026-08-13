// The followers modal's scroll container, or null if it has not mounted.
//
// An `execute_script` body. The modal has no data-testid on its scroller and no URL of its
// own, so this keys on a vkui class name — the one place in the project that does. The
// mitigation is *tallest*, not *first*: several .vkuiCustomScrollView__host elements exist
// and the runner-up measured 0x0, while the real one measured 2973px against a 613px
// viewport. If the modal ever stops scrolling, check this first.
var hosts = Array.from(document.querySelectorAll('.vkuiCustomScrollView__host'));
if (!hosts.length) {
  return null;
}
hosts.sort(function (a, b) {
  return b.scrollHeight - a.scrollHeight;
});
return hosts[0].scrollHeight > hosts[0].clientHeight ? hosts[0] : null;
