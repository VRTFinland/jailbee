// Recording-only logical clock. Native I/O remains live while scene time is stopped.
(() => {
  const RealDate = Date;
  const native = {setTimeout, setInterval, clearTimeout, clearInterval,
    requestAnimationFrame, cancelAnimationFrame, Date, now: performance.now.bind(performance)};
  let now = 0, epoch = 0, nextId = 0;
  const timers = new Map(), frames = new Map(), animations = new WeakMap();
  // A native task boundary drains the complete microtask queue, including nested
  // Promise/Vue jobs, without spending any logical scene time.
  const checkpoint = () => new Promise(resolve => native.setTimeout.call(window, resolve, 0));
  const io = {fetches: 0, subscriptions: new Set(), seq: -1, connected: false};
  Object.defineProperty(performance, 'now', {configurable: true, value: () => now});
  window.Date = class extends RealDate {
    constructor(...args) { super(...(args.length ? args : [epoch + now])); }
    static now() { return epoch + now; }
  };
  const schedule = (callback, delay = 0, repeat = false, args = []) => {
    const id = ++nextId;
    timers.set(id, {callback, at: now + Math.max(0, Number(delay) || 0),
      interval: repeat ? Math.max(1, Number(delay) || 0) : null, args});
    return id;
  };
  window.setTimeout = (callback, delay, ...args) => schedule(callback, delay, false, args);
  window.setInterval = (callback, delay, ...args) => schedule(callback, delay, true, args);
  window.clearTimeout = window.clearInterval = id => timers.delete(id);
  window.requestAnimationFrame = callback => { frames.set(++nextId, callback); return nextId; };
  window.cancelAnimationFrame = id => frames.delete(id);
  const fetch = window.fetch.bind(window);
  window.fetch = async (...args) => {
    io.fetches++;
    try {
      const response = await fetch(...args);
      // Headers are not readiness: retain the response until its body is fully
      // available, before the app starts parsing JSON and committing its view.
      if (response.body) await response.clone().arrayBuffer();
      return response;
    } finally { io.fetches--; }
  };
  const key = value => JSON.stringify(value);
  const Socket = window.WebSocket;
  window.WebSocket = class extends Socket {
    constructor(...args) {
      super(...args);
      this.addEventListener('message', event => {
        const message = JSON.parse(event.data);
        if (message.type === 'hello') io.connected = true;
        if (message.type === 'front_page') io.seq = message.view.seq;
        if (message.type === 'append' || message.type === 'subscribe_error')
          io.subscriptions.delete(key(message.key));
      });
    }
    send(data) {
      const message = JSON.parse(data);
      if (message.type === 'subscribe') io.subscriptions.add(key(message.key));
      if (message.type === 'unsubscribe') io.subscriptions.delete(key(message.key));
      super.send(data);
    }
  };
  window.__webshotsClock = {
    initialize(time, fixed) { now = time; epoch = fixed - time; },
    close() {
      for (const name of ['setTimeout', 'setInterval', 'clearTimeout', 'clearInterval',
        'requestAnimationFrame', 'cancelAnimationFrame', 'Date']) window[name] = native[name];
      Object.defineProperty(performance, 'now', {configurable: true, value: native.now});
    },
    async sample(time, callbacks = false) {
      // A frame's callbacks see one timestamp, including callbacks scheduled by timers.
      now = time;
      let count = 0;
      while (callbacks) {
        const due = [...timers].filter(([, timer]) => timer.at <= now)
          .sort((a, b) => a[1].at - b[1].at || a[0] - b[0])[0];
        if (!due) break;
        if (++count > 10000) throw new Error('webshots timer did not settle');
        const [id, timer] = due;
        if (timer.interval === null) timers.delete(id);
        else timer.at += timer.interval;
        timer.callback(...timer.args);
        await checkpoint();
      }
      if (callbacks) {
        const batch = [...frames.keys()];
        for (const id of batch) {
          const callback = frames.get(id); frames.delete(id);
          if (callback) { callback(now); await checkpoint(); }
        }
      }
      for (const animation of document.getAnimations()) {
        if (!animations.has(animation)) animations.set(animation, now);
        animation.pause();
        animation.currentTime = now - animations.get(animation);
        await animation.ready;
        animation.currentTime = now - animations.get(animation);
      }
      // Force layout so newly-created CSS animations are discovered before capture.
      document.documentElement.getBoundingClientRect();
    },
    async renderReady() {
      // Hover hit-testing and pseudo-element transitions are created by a native
      // rendering update, not by layout alone. Discover them at this scene time.
      await new Promise(resolve => native.requestAnimationFrame.call(window, resolve));
      await new Promise(resolve => native.requestAnimationFrame.call(window, resolve));
    },
    ready(seq) {
      return io.connected && io.seq >= seq && io.fetches === 0 && io.subscriptions.size === 0;
    }
  };
})();
