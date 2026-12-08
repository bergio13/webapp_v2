const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const vm = require("node:vm");

const workerSource = fs.readFileSync(path.join(__dirname, "../static/js/sw.js"), "utf8");
const origin = "https://kineto.example";

function loadWorker({ fetch, offlineResponse, names = [] } = {}) {
  const handlers = {};
  const deletedCaches = [];
  const stored = [];
  const precached = [];
  const cache = {
    addAll: async (entries) => precached.push(...entries),
    match: async (request) => request === origin + "/offline" ? offlineResponse : undefined,
    put: async (request) => stored.push(request.url)
  };
  vm.runInNewContext(workerSource, {
    self: {
      location: { origin },
      addEventListener: (event, handler) => { handlers[event] = handler; },
      skipWaiting: async () => {},
      clients: { claim: async () => {} }
    },
    caches: {
      keys: async () => names,
      open: async () => cache,
      delete: async (name) => deletedCaches.push(name)
    },
    fetch,
    Request,
    Response,
    URL
  });

  function dispatch(type, request) {
    let result;
    handlers[type]({
      request,
      waitUntil: (promise) => { result = promise; },
      respondWith: (promise) => { result = promise; }
    });
    return result;
  }

  return { dispatch, deletedCaches, stored, precached };
}

test("precaches the offline page without account credentials", async () => {
  const worker = loadWorker();
  await worker.dispatch("install");
  const offline = worker.precached.find((entry) => entry.url === origin + "/offline");

  assert.equal(offline.credentials, "omit");
  assert.ok(worker.precached.filter((entry) => typeof entry === "string")
    .every((entry) => entry.startsWith("/static/") || entry === "/manifest.json"));
});

test("displays the offline page when navigation cannot reach the server", async () => {
  const worker = loadWorker({
    fetch: async () => { throw new Error("offline"); },
    offlineResponse: new Response("Offline page")
  });

  const response = await worker.dispatch("fetch", {
    url: origin + "/home",
    method: "GET",
    mode: "navigate"
  });

  assert.equal(await response.text(), "Offline page");
  assert.deepEqual(worker.stored, []);
});

test("returns network navigation without caching the page", async () => {
  const worker = loadWorker({ fetch: async () => new Response("Library page") });

  const response = await worker.dispatch("fetch", {
    url: origin + "/home",
    method: "GET",
    mode: "navigate"
  });

  assert.equal(await response.text(), "Library page");
  assert.deepEqual(worker.stored, []);
});

test("removes old Kineto caches and preserves unrelated caches", async () => {
  const worker = loadWorker({
    names: ["kineto-runtime-v1.0.0", "kineto-static-v1.0.3", "kineto-static-v1.0.4", "other-app"]
  });
  await worker.dispatch("activate");

  assert.deepEqual(worker.deletedCaches, ["kineto-runtime-v1.0.0", "kineto-static-v1.0.3"]);
});
