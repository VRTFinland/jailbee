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
  const io = {fetches: 0, sockets: new Set(), expected: new Map()};
  const bounded = (promise, label, timeout = 1000) => new Promise((resolve, reject) => {
    const id = native.setTimeout.call(window,
      () => reject(new Error(`webshots ${label} did not settle`)), timeout);
    Promise.resolve(promise).then(value => { native.clearTimeout.call(window, id); resolve(value); },
      error => { native.clearTimeout.call(window, id); reject(error); });
  });
  const invoke = (callback, args) => {
    try { typeof callback === 'function' ? callback(...args) : (0, eval)(String(callback)); }
    catch (error) { console.error(error); }
  };
  Object.defineProperty(performance, 'now', {configurable: true, value: () => now});
  function SceneDate(...args) {
    if (!new.target) return new RealDate(epoch + now).toString();
    return Reflect.construct(RealDate, args.length ? args : [epoch + now], new.target);
  }
  Object.setPrototypeOf(SceneDate, RealDate);
  SceneDate.prototype = RealDate.prototype;
  SceneDate.now = () => epoch + now;
  window.Date = SceneDate;
  addEventListener('pagehide', () => {
    try { sessionStorage.setItem('webshots.time', String(now)); } catch {}
  });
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
  const key = value => JSON.stringify([value.prefix, value.agent,
    value.session_id, value.subagent_id || null]);
  const Socket = window.WebSocket;
  window.WebSocket = class extends Socket {
    constructor(...args) {
      super(...args);
      this.io = {connected: false, seq: -1, subscriptions: new Map(),
        offsets: new Map(), settings: [], menus: false, details: new Set(), checking: new Set()};
      io.sockets.add(this.io);
      this.addEventListener('close', () => {
        this.io.connected = false; this.io.seq = -1;
        io.sockets.delete(this.io);
      });
      this.addEventListener('message', event => {
        const message = JSON.parse(event.data), state = this.io;
        if (message.type === 'hello') state.connected = true;
        if (message.type === 'front_page') state.seq = message.view.seq;
        // Menus are a coalesced subscription, not one reply per explicit request.
        if (message.type === 'action_menus') state.menus = false;
        if (message.type === 'card_settings' || message.type === 'card_settings_error') {
          const index = message.request_id == null ? 0 : state.settings.indexOf(message.request_id);
          if (index >= 0) state.settings.splice(index, 1);
        }
        if (message.type === 'container_details' || message.type === 'container_details_error')
          state.details.delete(message.request_id);
        if (message.type === 'append') {
          state.subscriptions.set(key(message.key), false);
          state.offsets.set(key(message.key), message.offset);
          if (message.chat) {
            if (message.chat.code === 'checking') state.checking.add(key(message.key));
            else state.checking.delete(key(message.key));
          }
        }
        if (message.type === 'subscribe_error') {
          state.subscriptions.delete(key(message.key)); state.offsets.delete(key(message.key));
          state.checking.delete(key(message.key));
        }
      });
    }
    send(data) {
      const message = JSON.parse(data), state = this.io;
      if (message.type === 'get_action_menus') state.menus = true;
      if (message.type === 'get_card_settings' || message.type === 'set_card_settings')
        state.settings.push(message.request_id ?? null);
      if (message.type === 'container_details') {
        // The server cancels the previous panel request without a reply.
        state.details.clear(); state.details.add(message.request_id);
      }
      if (message.type === 'subscribe') state.subscriptions.set(key(message.key), true);
      if (message.type === 'unsubscribe') {
        state.subscriptions.delete(key(message.key)); state.offsets.delete(key(message.key));
        state.checking.delete(key(message.key));
      }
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
        invoke(timer.callback, timer.args);
        await checkpoint();
      }
      if (callbacks) {
        const batch = [...frames.keys()];
        for (const id of batch) {
          const callback = frames.get(id); frames.delete(id);
          if (callback) { invoke(callback, [now]); await checkpoint(); }
        }
      }
      for (const animation of document.getAnimations()) {
        if (!animations.has(animation)) animations.set(animation, now);
        animation.pause();
        animation.currentTime = now - animations.get(animation);
        await bounded(animation.ready, 'animation readiness');
        animation.currentTime = now - animations.get(animation);
      }
      // Force layout so newly-created CSS animations are discovered before capture.
      document.documentElement.getBoundingClientRect();
    },
    async renderReady() {
      // Hover hit-testing and pseudo-element transitions are created by a native
      // rendering update, not by layout alone. Discover them at this scene time.
      await bounded(new Promise(resolve => native.requestAnimationFrame.call(window, resolve)), 'render');
      await bounded(new Promise(resolve => native.requestAnimationFrame.call(window, resolve)), 'render');
    },
    expectTranscript(value, offset) { io.expected.set(key(value), offset); },
    ready(seq) {
      const sockets = [...io.sockets];
      return io.fetches === 0 && (seq < 0 || sockets.some(s => s.connected && s.seq >= seq)) &&
        sockets.every(s => s.connected && s.settings.length === 0 && !s.menus && s.details.size === 0 && s.checking.size === 0 &&
          [...s.subscriptions.values()].every(pending => !pending)) &&
        [...io.expected].every(([id, offset]) => !sockets.some(s => s.subscriptions.has(id)) ||
          sockets.some(s => (s.offsets.get(id) ?? -1) >= offset));
    }
  };
})();
