// True once the community page has both things the subscribers scrape needs.
//
// An `execute_script` body. They arrive at different times and waiting for only one reads
// page_source while the document tail is still in flight — which yields a silently empty
// member seed and a null members_count. The prefetch blob carries the authoritative total
// and the free first 40 members; the widget is what opens the followers modal.
return (
  !!(window.cur && window.cur.apiPrefetchCache) &&
  !!document.querySelector('[data-testid="group-followers"]')
);
