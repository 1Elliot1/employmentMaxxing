// EmploymentMaxxing front-end behaviour.
// The Content-Security-Policy forbids inline scripts and on*= attributes, so everything is wired
// here with event listeners and data-* attributes.
(function () {
  "use strict";

  var notResponding = false;

  function showError(message) {
    var box = document.getElementById("flash");
    if (!box) {
      return;
    }
    box.textContent = message;
    box.hidden = false;
    notResponding = false;
  }

  function clearError() {
    notResponding = false;
    var box = document.getElementById("flash");
    if (box) {
      box.hidden = true;
      box.textContent = "";
    }
  }

  // HTMX wires up swapped-in content a moment after inserting it (the new nodes carry the
  // htmx-added class until then). A form submitted in that gap, by a quick click or key press,
  // would be posted by the browser itself and refused by the CSRF check with a bare 403 page.
  // Hold such a submit back and resend it, through the same button, once HTMX is ready.
  document.addEventListener(
    "submit",
    function (event) {
      var form = event.target;
      var pending = form && form.closest ? form.closest(".htmx-added") : null;
      if (!pending) {
        return;
      }
      event.preventDefault();
      event.stopImmediatePropagation();
      var submitter = event.submitter || null;
      pending.addEventListener(
        "htmx:load",
        function () {
          if (submitter && form.contains(submitter)) {
            submitter.click();
          } else if (form.requestSubmit) {
            form.requestSubmit();
          }
        },
        { once: true }
      );
    },
    true
  );

  // Move keyboard/screen-reader focus to the new results after a search updates them.
  document.addEventListener("htmx:afterSwap", function (event) {
    var target = event.detail.target;
    if (target && target.id === "results") {
      var heading = target.querySelector("[data-focus-on-swap]");
      if (heading && document.activeElement && document.activeElement.id !== "q") {
        heading.focus({ preventScroll: true });
      }
    }
  });

  // Show/hide for key fields (FR-104): <button data-toggle-secret="input-id" aria-pressed="false">.
  document.addEventListener("click", function (event) {
    var button = event.target.closest ? event.target.closest("[data-toggle-secret]") : null;
    if (!button) {
      return;
    }
    var input = document.getElementById(button.getAttribute("data-toggle-secret"));
    if (!input) {
      return;
    }
    var showing = input.type === "text";
    input.type = showing ? "password" : "text";
    button.setAttribute("aria-pressed", showing ? "false" : "true");
    button.firstChild.textContent = showing ? "Show" : "Hide";
  });

  // After a form comes back with errors, move focus to the error summary.
  document.addEventListener("htmx:afterSwap", function (event) {
    var summary = event.detail.target && event.detail.target.querySelector
      ? event.detail.target.querySelector(".notice--problem[data-focus-on-swap]")
      : null;
    if (summary) {
      summary.focus();
    }
  });

  // ---- Tracker (FR-907) ------------------------------------------------------------------
  // Kanban drag and drop uses the browser's own drag events. Dropping a card on another list
  // posts the new status; the server sends back the whole board. The "Move to" menu on every
  // card does the same without a mouse.
  var dragged = null;

  function kanbanList(node) {
    return node && node.closest ? node.closest("[data-kanban-column]") : null;
  }

  function clearDropTargets() {
    document.querySelectorAll(".is-drop-target").forEach(function (el) {
      el.classList.remove("is-drop-target");
    });
  }

  document.addEventListener("dragstart", function (event) {
    var card = event.target.closest ? event.target.closest("[data-application-id]") : null;
    if (!card) {
      return;
    }
    dragged = card;
    card.classList.add("is-dragging");
    event.dataTransfer.effectAllowed = "move";
    event.dataTransfer.setData("text/plain", card.getAttribute("data-application-id"));
  });

  document.addEventListener("dragend", function () {
    if (dragged) {
      dragged.classList.remove("is-dragging");
    }
    dragged = null;
    clearDropTargets();
  });

  document.addEventListener("dragover", function (event) {
    var list = kanbanList(event.target);
    if (!list || !dragged) {
      return;
    }
    event.preventDefault(); // allows the drop
    event.dataTransfer.dropEffect = "move";
    if (!list.classList.contains("is-drop-target")) {
      clearDropTargets();
      list.classList.add("is-drop-target");
    }
  });

  document.addEventListener("drop", function (event) {
    var list = kanbanList(event.target);
    if (!list || !dragged) {
      return;
    }
    event.preventDefault();
    var card = dragged;
    clearDropTargets();
    if (kanbanList(card) === list || !window.htmx) {
      return;
    }
    var id = card.getAttribute("data-application-id");
    window.htmx.ajax("POST", "/tracker/" + id + "/status", {
      source: card,
      target: "#tracker-body",
      swap: "outerHTML",
      values: { status: list.getAttribute("data-kanban-column") }
    });
  });

  // When a swap removed the focused control (the board was redrawn, a form came back), put focus
  // somewhere sensible: the moved card's menu, an error summary, or the new content's heading.
  document.addEventListener("htmx:afterSettle", function () {
    if (document.activeElement && document.activeElement !== document.body) {
      return;
    }
    var next =
      document.querySelector("#tracker-body [data-focus-after-swap]") ||
      document.querySelector(".notice--problem[data-focus-on-swap]") ||
      document.querySelector(
        "#settings-body [data-focus-on-swap], #application-detail [data-focus-on-swap], #import-step [data-focus-on-swap], #triage-card [data-focus-on-swap]"
      );
    if (next) {
      next.focus();
    }
  });

  // The application drawer: focus its heading when it opens; Close empties it and returns focus.
  var drawerOpener = null;
  document.addEventListener("htmx:beforeRequest", function (event) {
    var target = event.detail.target;
    if (target && target.id === "drawer") {
      drawerOpener = event.detail.elt;
    }
  });
  // P-049: the Companies list reloads itself when companies are added or their jobs come in
  // ("companies-changed"). Skip that while a Rename is open or focus is in the list, so nothing
  // typed or focused is lost; the next change, or reloading the page, brings it up to date.
  document.addEventListener("htmx:beforeRequest", function (event) {
    var list = event.detail.elt;
    if (list && list.id === "company-list") {
      if (list.querySelector("details[open]") || list.contains(document.activeElement)) {
        event.preventDefault();
      }
    }
  });
  // P-050: when a refresh ends, the header's last poll sends "refresh-finished" with how many new
  // jobs it brought in. An empty Search reloads its results by itself (hx-trigger in
  // results.html); with results on screen, a note offers to show the latest instead of swapping
  // the list under the reader.
  document.addEventListener("refresh-finished", function (event) {
    var note = document.querySelector("[data-refresh-note]");
    var found = event.detail && typeof event.detail.new === "number" ? event.detail.new : 0;
    if (!note || found < 1 || document.querySelector("[data-reload-on-refresh]")) {
      return;
    }
    note.querySelector("[data-refresh-count]").textContent = found === 1 ? "1 new job" : found.toLocaleString("en-US") + " new jobs";
    note.querySelector("[data-refresh-link]").setAttribute("href", window.location.pathname + window.location.search);
    note.hidden = false;
  });
  document.addEventListener("htmx:afterSwap", function (event) {
    var target = event.detail.target;
    if (target && target.id === "drawer") {
      var heading = target.querySelector("[data-focus-on-swap]");
      if (heading) {
        heading.focus();
      }
    }
  });
  document.addEventListener("click", function (event) {
    var button = event.target.closest ? event.target.closest("[data-close-drawer]") : null;
    if (!button) {
      return;
    }
    var drawer = document.getElementById("drawer");
    if (drawer) {
      drawer.innerHTML = "";
    }
    if (drawerOpener && document.body.contains(drawerOpener)) {
      drawerOpener.focus();
    }
  });

  // ---- Triage shortcuts (FR-605) ---------------------------------------------------------
  // j/k/s/d/o/a/? press the control carrying the matching data-triage-key, so every shortcut
  // does exactly what clicking that control does. Ignored while typing or choosing from a list.
  document.addEventListener("keydown", function (event) {
    if (!document.querySelector("[data-triage]") || event.ctrlKey || event.metaKey || event.altKey) {
      return;
    }
    var target = event.target;
    var tag = target && target.tagName ? target.tagName.toLowerCase() : "";
    if (tag === "input" || tag === "textarea" || tag === "select" || (target && target.isContentEditable)) {
      return;
    }
    var key = event.key === "?" ? "?" : String(event.key || "").toLowerCase();
    if (event.repeat && key !== "j" && key !== "k") { // held down, it would act on job after job (P-105)
      return;
    }
    var card = document.getElementById("triage-card");
    var controls = document.querySelectorAll("#triage-card [data-triage-key]");
    for (var i = 0; i < controls.length; i += 1) {
      if (controls[i].getAttribute("data-triage-key") === key) {
        event.preventDefault();
        pressWhenReady(card, controls[i]);
        return;
      }
    }
  });

  // HTMX wires up freshly swapped content a moment after inserting it (it carries the htmx-added
  // class until then). A shortcut pressed in that gap would make the browser submit the form
  // itself, so wait for the card's htmx:load before pressing the control.
  function pressWhenReady(card, control) {
    if (card && card.classList.contains("htmx-added")) {
      card.addEventListener(
        "htmx:load",
        function () {
          control.click();
        },
        { once: true }
      );
      return;
    }
    control.click();
  }

  // P-005: on screens narrower than the two-column layout, Search's filter panel would push the
  // first result several screens down, so it starts closed there (its summary says how many
  // filters are on). The page renders it open, so wide screens and no-script readers keep it.
  if (window.matchMedia && window.matchMedia("(max-width: 1023.98px)").matches) {
    document.querySelectorAll("details[data-close-narrow]").forEach(function (panel) {
      panel.open = false;
    });
  }

  // P-023: relative times marked data-live (the header's "Last refresh 5 minutes ago") keep counting
  // while the page stays open. They count from the server's clock when the page was drawn
  // (data-now-ms) plus the time since this script first saw them, so they agree with the server.
  var UNITS = [
    [31536000, "year"],
    [2592000, "month"],
    [604800, "week"],
    [86400, "day"],
    [3600, "hour"],
    [60, "minute"],
  ];

  function relativeText(seconds) {
    var future = seconds < 0;
    seconds = Math.abs(seconds);
    for (var i = 0; i < UNITS.length; i++) {
      if (seconds >= UNITS[i][0]) {
        var count = Math.floor(seconds / UNITS[i][0]);
        var text = count + " " + UNITS[i][1] + (count === 1 ? "" : "s");
        return future ? "in " + text : text + " ago";
      }
    }
    return "just now";
  }

  function updateLiveTimes() {
    var now = Date.now();
    document.querySelectorAll("time[data-live]").forEach(function (node) {
      if (!node.dataset.seenMs) {
        node.dataset.seenMs = String(now);
        return; // just drawn by the server: its text is current
      }
      var elapsed = Number(node.dataset.nowMs) + (now - Number(node.dataset.seenMs)) - Number(node.dataset.whenMs);
      var text = isNaN(elapsed) ? node.textContent : relativeText(Math.floor(elapsed / 1000));
      if (text !== node.textContent) {
        node.textContent = text;
      }
    });
  }

  updateLiveTimes();
  window.setInterval(updateLiveTimes, 30000);

  // P-173: the message stays until the user does something else. The header asks for the refresh's
  // progress every 2 s, and those requests (no event, or one of the app's own) mustn't clear it.
  document.addEventListener("htmx:beforeRequest", function (event) {
    var config = event.detail.requestConfig;
    var trigger = config && config.triggeringEvent;
    if (trigger && !(trigger instanceof CustomEvent)) {
      clearError();
    }
  });

  document.addEventListener("htmx:responseError", function (event) {
    var status = event.detail.xhr ? event.detail.xhr.status : "?";
    showError("Something went wrong (error " + status + "). Please try again.");
  });

  document.addEventListener("htmx:sendError", function () {
    showError("The app isn't responding. Is its window still open?");
    notResponding = true;
  });

  // Once anything gets through again, "isn't responding" is no longer true.
  document.addEventListener("htmx:afterRequest", function (event) {
    if (notResponding && event.detail.successful) {
      clearError();
    }
  });
})();
