// MCP-PEL workspace service worker (W1, ADR-0035), MCP-PEL's own code (no PWA plugin).
// It keeps only the app's static files, so the workspace can start offline and be installed.
// It never stores an API answer, a sign-in step or anything private: those always go to the
// network, and fail plainly when it is not there.
const CACHE = "pel-workspace-v1";
const SHELL = ["./", "./manifest.webmanifest", "./icon-192.png", "./icon-512.png"];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE).then((cache) => cache.addAll(SHELL)).then(() => self.skipWaiting()),
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) => Promise.all(keys.filter((key) => key !== CACHE).map((key) => caches.delete(key))))
      .then(() => self.clients.claim()),
  );
});

function cacheable(url) {
  const base = new URL(self.registration.scope).pathname; // "/workspace/"
  if (url.origin !== self.location.origin || !url.pathname.startsWith(base)) return null;
  const rest = url.pathname.slice(base.length);
  if (rest.startsWith("api/") || rest.startsWith("auth/") || rest === "sw.js") return null;
  if (rest.startsWith("assets/")) return "asset"; // content-hashed names: never change
  if (rest === "" || SHELL.includes(`./${rest}`)) return "shell";
  return null;
}

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;
  const kind = cacheable(new URL(request.url));
  if (kind === null) return; // the network, untouched
  if (kind === "asset") {
    event.respondWith(
      caches.match(request).then(
        (hit) =>
          hit ||
          fetch(request).then((response) => {
            if (response.ok) {
              const copy = response.clone();
              caches.open(CACHE).then((cache) => cache.put(request, copy));
            }
            return response;
          }),
      ),
    );
    return;
  }
  // The page shell: the network first (a new release), the cached copy when offline.
  event.respondWith(
    fetch(request)
      .then((response) => {
        if (response.ok) {
          const copy = response.clone();
          caches.open(CACHE).then((cache) => cache.put(request, copy));
        }
        return response;
      })
      .catch(() => caches.match(request).then((hit) => hit || caches.match("./"))),
  );
});
