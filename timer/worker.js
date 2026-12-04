// Public market feeds are no longer served by this Worker.
export default {
  async scheduled() {
    // GitHub Actions builds the public site on its own schedule.
  },
  async fetch(request) {
    const path = new URL(request.url).pathname;
    return path === "/quotes"
      ? new Response("Quote service retired.", {status: 410, headers: {"Cache-Control": "no-store"}})
      : new Response("KCDT timer retired.");
  },
};
