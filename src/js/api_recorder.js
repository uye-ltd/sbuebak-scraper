// Record the API responses VK's own frontend receives.
//
// Injected through Page.addScriptToEvaluateOnNewDocument, so it runs before VK's bundle and
// survives SPA navigation. Some VK resources are API-only and never embedded in the page —
// the member list past the first 40, an audio collection past the first page — and no access
// token is recoverable from the HTML, so we cannot issue those calls ourselves. Instead we
// wrap fetch and XMLHttpRequest and keep every matching response the page receives.
//
// __VK_CAPTURE_PATTERNS__ is replaced with a JSON array of method-name fragments before
// injection (see browser.recorder_source). Matching is case-insensitive against the request
// URL *and* body: the method name rides in the URL for plain calls, but batch.call names no
// method in its URL at all and only the body says what is inside.
//
// Two rules this file must keep: never throw into VK's promise chain, and never consume a
// response body the page still needs (hence res.clone()). An interceptor that breaks the
// page it observes collects nothing.
(function () {
  if (window.__vkCapture) {
    return;
  }
  window.__vkCapture = [];

  var PATTERNS = __VK_CAPTURE_PATTERNS__;
  var LIMIT = 5000;

  function noop() {}

  function bodyText(body) {
    try {
      if (!body) {
        return "";
      }
      if (typeof body === "string") {
        return body;
      }
      if (typeof URLSearchParams !== "undefined" && body instanceof URLSearchParams) {
        return body.toString();
      }
      if (typeof FormData !== "undefined" && body instanceof FormData) {
        var parts = [];
        body.forEach(function (v, k) {
          parts.push(k + "=" + v);
        });
        return parts.join("&");
      }
      return String(body);
    } catch (e) {
      return "";
    }
  }

  function wanted(url, body) {
    try {
      var haystack = (String(url || "") + " " + (body || "")).toLowerCase();
      return PATTERNS.some(function (pattern) {
        return haystack.indexOf(pattern.toLowerCase()) !== -1;
      });
    } catch (e) {
      return false;
    }
  }

  function record(url, body, text) {
    try {
      if (window.__vkCapture.length >= LIMIT) {
        return;
      }
      window.__vkCapture.push({
        url: String(url || ""),
        body: body || "",
        response: JSON.parse(text)
      });
    } catch (e) {
      /* not JSON — ignore rather than break the page */
    }
  }

  var origFetch = window.fetch;
  if (typeof origFetch === "function") {
    window.fetch = function (input, init) {
      var url = "";
      try {
        url = typeof input === "string" ? input : (input && input.url) || "";
      } catch (e) {}
      var body = bodyText(init && init.body);
      var promise = origFetch.apply(this, arguments);
      try {
        if (wanted(url, body)) {
          promise.then(function (res) {
            // clone() so the page still gets an unread body
            try {
              res
                .clone()
                .text()
                .then(function (t) {
                  record(url, body, t);
                }, noop);
            } catch (e) {}
          }, noop);
        }
      } catch (e) {}
      return promise;
    };
  }

  var xhr = window.XMLHttpRequest && window.XMLHttpRequest.prototype;
  if (xhr) {
    var origOpen = xhr.open;
    var origSend = xhr.send;
    xhr.open = function (method, url) {
      try {
        this.__vkUrl = url;
      } catch (e) {}
      return origOpen.apply(this, arguments);
    };
    xhr.send = function (body) {
      var self = this;
      var text = bodyText(body);
      try {
        self.addEventListener("load", function () {
          try {
            if (wanted(self.__vkUrl, text)) {
              record(self.__vkUrl, text, self.responseText);
            }
          } catch (e) {}
        });
      } catch (e) {}
      return origSend.apply(this, arguments);
    };
  }
})();
