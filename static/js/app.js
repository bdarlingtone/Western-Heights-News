/* Western Heights News — dashboard interactions (vanilla JS, CSP-safe) */
(function () {
  "use strict";

  /* ---------- Mobile navigation ---------- */
  var sidebar = document.getElementById("sidebar");
  var overlay = document.getElementById("overlay");
  var menuBtn = document.getElementById("menuBtn");
  function closeMenu() {
    if (sidebar) sidebar.classList.remove("open");
    if (overlay) overlay.classList.remove("show");
  }
  if (menuBtn && sidebar) {
    menuBtn.addEventListener("click", function () {
      sidebar.classList.toggle("open");
      if (overlay) overlay.classList.toggle("show", sidebar.classList.contains("open"));
    });
  }
  if (overlay) overlay.addEventListener("click", closeMenu);
  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape") closeMenu();
  });

  /* ---------- Live local clock (Africa/Blantyre) ---------- */
  var clock = document.getElementById("clock");
  function tick() {
    if (!clock) return;
    try {
      clock.textContent = new Intl.DateTimeFormat("en-GB", {
        timeZone: "Africa/Blantyre",
        hour: "2-digit",
        minute: "2-digit",
        hour12: false
      }).format(new Date());
    } catch (err) {
      clock.textContent = "--:--";
    }
  }
  tick();
  setInterval(tick, 15000);

  /* ---------- Flash dismissal ---------- */
  document.querySelectorAll("[data-flash]").forEach(function (flash) {
    var close = flash.querySelector(".flash-close");
    if (close) {
      close.addEventListener("click", function () { flash.remove(); });
    }
    setTimeout(function () {
      flash.style.transition = "opacity .4s ease";
      flash.style.opacity = "0";
      setTimeout(function () { flash.remove(); }, 420);
    }, 9000);
  });

  /* ---------- Tabs ---------- */
  document.querySelectorAll("[data-tabs]").forEach(function (group) {
    var tabs = group.querySelectorAll(".tab");
    tabs.forEach(function (tab) {
      tab.addEventListener("click", function () {
        var target = tab.getAttribute("data-target");
        tabs.forEach(function (t) { t.classList.toggle("active", t === tab); });
        group.querySelectorAll(".tab-panel").forEach(function (panel) {
          panel.classList.toggle("active", panel.id === target);
        });
      });
    });
  });

  /* ---------- Toast helper ---------- */
  function toast(message, isError) {
    var stack = document.querySelector(".toast-stack");
    if (!stack) {
      stack = document.createElement("div");
      stack.className = "toast-stack";
      document.body.appendChild(stack);
    }
    var node = document.createElement("div");
    node.className = "toast" + (isError ? " error" : "");
    node.textContent = message;
    stack.appendChild(node);
    setTimeout(function () { node.remove(); }, 6500);
  }
  window.whnToast = toast;

  /* ---------- Test-source probe ---------- */
  document.querySelectorAll("[data-test-source]").forEach(function (button) {
    button.addEventListener("click", async function () {
      var input = document.getElementById(button.getAttribute("data-test-source"));
      var csrf = document.querySelector('meta[name="csrf-token"]');
      if (!input || !input.value) { toast("Enter a feed URL first", true); return; }
      button.disabled = true;
      var original = button.textContent;
      button.textContent = "Testing…";
      try {
        var body = new FormData();
        body.append("feed_url", input.value);
        body.append("csrf_token", csrf ? csrf.content : "");
        var response = await fetch("/actions/test-source", { method: "POST", body: body, credentials: "same-origin" });
        var data = await response.json();
        if (data.ok) {
          toast("Feed OK — " + data.entries + " entries found. Sample: " + (data.sample[0] ? data.sample[0].title.slice(0, 70) : "none"));
        } else {
          toast("Feed failed: " + (data.error || "unknown error"), true);
        }
      } catch (err) {
        toast("Network error while testing the feed", true);
      } finally {
        button.disabled = false;
        button.textContent = original;
      }
    });
  });

  /* ---------- Provider tests ---------- */
  document.querySelectorAll("[data-test-channel]").forEach(function (button) {
    button.addEventListener("click", async function () {
      var channel = button.getAttribute("data-test-channel");
      var inputId = button.getAttribute("data-target-input");
      var input = inputId ? document.getElementById(inputId) : null;
      var csrf = document.querySelector('meta[name="csrf-token"]');
      button.disabled = true;
      var original = button.textContent;
      button.textContent = "Sending…";
      try {
        var body = new FormData();
        body.append("to", input ? input.value : "");
        body.append("csrf_token", csrf ? csrf.content : "");
        var response = await fetch("/actions/test-" + channel, { method: "POST", body: body, credentials: "same-origin" });
        var data = await response.json();
        toast((data.ok ? "Sent ✓ " : "Failed: ") + (data.detail || data.status || ""), !data.ok);
      } catch (err) {
        toast("Request failed: " + err.message, true);
      } finally {
        button.disabled = false;
        button.textContent = original;
      }
    });
  });

  /* ---------- Confirm dialogs ---------- */
  document.querySelectorAll("form[data-confirm]").forEach(function (form) {
    form.addEventListener("submit", function (event) {
      if (!window.confirm(form.getAttribute("data-confirm"))) {
        event.preventDefault();
      }
    });
  });

  /* ---------- Auto-refresh overview counters every 60s ---------- */
  var refreshTarget = document.getElementById("liveTotals");
  if (refreshTarget) {
    setInterval(async function () {
      try {
        var response = await fetch("/api/v1/summary", { credentials: "same-origin", headers: { Accept: "application/json" } });
        if (!response.ok) return;
        var data = await response.json();
        Object.keys(data.totals).forEach(function (key) {
          var node = document.querySelector('[data-total="' + key + '"]');
          if (node) node.textContent = data.totals[key];
        });
      } catch (err) { /* transient — ignore */ }
    }, 60000);
  }

  /* ---------- Select-all for copy fields ---------- */
  document.querySelectorAll("input[data-copy], code[data-copy]").forEach(function (node) {
    node.addEventListener("click", function () {
      var value = node.value || node.textContent;
      if (navigator.clipboard) navigator.clipboard.writeText(value).then(function () { toast("Copied to clipboard"); });
      if (node.select) node.select();
    });
  });
})();
