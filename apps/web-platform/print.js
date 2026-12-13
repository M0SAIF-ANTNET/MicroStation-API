// The print page's only script: print once when asked, and nothing else.
// It lives in a file rather than inline so the page keeps the dashboard's
// Content-Security-Policy (script-src 'self') with no exception.
(function () {
  const body = document.body;
  const button = document.getElementById("print-now");
  if (button) button.addEventListener("click", () => window.print());
  if (body.dataset.auto === "1") {
    window.addEventListener("load", () => setTimeout(() => window.print(), 250));
  }
})();
