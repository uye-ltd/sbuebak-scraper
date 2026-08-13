// True once a music page has rendered actual content — track rows or playlist cells.
// An `execute_script` body: page_load_strategy="none" means driver.get() proves nothing,
// and VK's React bootstrap keeps running for seconds after readyState=complete.
return (
  document.querySelectorAll('[data-testid="MusicTrackRow"]').length > 0 ||
  document.querySelectorAll('[data-testid="MusicPlaylistItem_Cell"]').length > 0
);
