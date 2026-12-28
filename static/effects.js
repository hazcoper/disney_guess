"use strict";

/** Flashes, sounds and fireworks. Sounds are synthesized, so there are no files to load. */
const effects = (() => {
  let muted = localStorage.getItem("muted") === "1";
  let audio = null;

  // --- sound ---

  /** One note that starts sharply and fades out. */
  function note(ctx, out, { type = "sine", from, to = from, at = 0, length, volume }) {
    const start = ctx.currentTime + at;
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = type;
    osc.frequency.setValueAtTime(from, start);
    osc.frequency.exponentialRampToValueAtTime(to, start + length);
    gain.gain.setValueAtTime(0.0001, start);
    gain.gain.exponentialRampToValueAtTime(volume, start + 0.012);
    gain.gain.exponentialRampToValueAtTime(0.0001, start + length);
    osc.connect(gain).connect(out);
    osc.start(start);
    osc.stop(start + length);
  }

  /** A bright rising chime, C E G C, with a bell-like overtone. */
  function correctSound(ctx, out) {
    [523.25, 659.25, 783.99, 1046.5].forEach((from, i) => {
      const last = i === 3;
      note(ctx, out, { type: "triangle", from, at: i * 0.075, length: last ? 0.8 : 0.35, volume: 0.22 });
      note(ctx, out, { from: from * 3, at: i * 0.075, length: last ? 0.5 : 0.2, volume: 0.05 });
    });
  }

  /** Two low, falling "uh-uh" notes, softened by a filter. */
  function wrongSound(ctx, out) {
    const filter = ctx.createBiquadFilter();
    filter.type = "lowpass";
    filter.frequency.value = 900;
    filter.connect(out);
    note(ctx, filter, { type: "sawtooth", from: 196, to: 175, length: 0.16, volume: 0.3 });
    note(ctx, filter, { type: "sawtooth", from: 147, to: 110, at: 0.17, length: 0.32, volume: 0.34 });
  }

  /** A soft firework pop: filtered noise that dies away. */
  function popSound(ctx, out) {
    const length = 0.35;
    const buffer = ctx.createBuffer(1, ctx.sampleRate * length, ctx.sampleRate);
    const samples = buffer.getChannelData(0);
    for (let i = 0; i < samples.length; i++) {
      samples[i] = (Math.random() * 2 - 1) * (1 - i / samples.length) ** 4;
    }
    const source = ctx.createBufferSource();
    const filter = ctx.createBiquadFilter();
    const gain = ctx.createGain();
    source.buffer = buffer;
    filter.type = "lowpass";
    filter.frequency.value = 1400;
    gain.gain.value = 0.18;
    source.connect(filter).connect(gain).connect(out);
    source.start();
  }

  function play(sound) {
    if (muted) return;
    try {
      audio ??= new AudioContext();
      audio.resume();
      sound(audio, audio.destination);
    } catch (error) {
      console.warn("Sound unavailable", error);
    }
  }

  // --- flash ---

  let flashTimer;
  function flash(kind) {
    const node = document.getElementById("flash");
    clearTimeout(flashTimer);
    node.className = "";
    void node.offsetWidth; // restart the animation
    node.className = `on ${kind}`;
    flashTimer = setTimeout(() => { node.className = ""; }, 700);
  }

  // --- fireworks ---

  const COLORS = ["#ffc94d", "#ff6f91", "#6fe0a5", "#6fc3ff", "#c79bff", "#ffffff"];
  const BURSTS = 6;
  let animation = 0;

  function fireworks() {
    if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    cancelAnimationFrame(animation);
    const canvas = document.getElementById("fireworks");
    const scale = Math.min(devicePixelRatio || 1, 2);
    const width = innerWidth, height = innerHeight;
    canvas.width = width * scale;
    canvas.height = height * scale;
    canvas.hidden = false;
    const ctx = canvas.getContext("2d");
    ctx.scale(scale, scale);
    ctx.lineCap = "round";

    let sparks = [];
    let launched = 0;
    const begin = performance.now();
    let before = begin;

    function burst() {
      const x = width * (0.15 + Math.random() * 0.7);
      const y = height * (0.15 + Math.random() * 0.4);
      const color = COLORS[launched % COLORS.length];
      const reach = Math.min(width, height) * 0.45;
      for (let i = 0; i < 44; i++) {
        const angle = (i / 44) * Math.PI * 2;
        const speed = reach * (0.45 + Math.random() * 0.55);
        sparks.push({
          x, y, color, life: 1, fade: 0.8 + Math.random() * 0.5,
          vx: Math.cos(angle) * speed, vy: Math.sin(angle) * speed,
        });
      }
      launched++;
      play(popSound);
    }

    function step(now) {
      const dt = Math.min((now - before) / 1000, 0.05);
      before = now;
      if (launched < BURSTS && now - begin >= launched * 260) burst();
      ctx.clearRect(0, 0, width, height);
      for (const s of sparks) {
        const drag = Math.exp(-2.2 * dt);
        s.vx *= drag;
        s.vy = s.vy * drag + 160 * dt;
        s.x += s.vx * dt;
        s.y += s.vy * dt;
        s.life -= s.fade * dt;
        ctx.globalAlpha = Math.max(s.life, 0);
        ctx.strokeStyle = s.color;
        ctx.lineWidth = 3;
        ctx.beginPath();
        ctx.moveTo(s.x, s.y);
        ctx.lineTo(s.x - s.vx * 0.05, s.y - s.vy * 0.05);
        ctx.stroke();
      }
      sparks = sparks.filter((s) => s.life > 0);
      if (sparks.length || launched < BURSTS) animation = requestAnimationFrame(step);
      else canvas.hidden = true;
    }
    animation = requestAnimationFrame(step);
  }

  return {
    correct() { flash("right"); play(correctSound); },
    wrong() { flash("wrong"); play(wrongSound); },
    pop() { play(popSound); },
    fireworks,
    get muted() { return muted; },
    toggleMute() {
      muted = !muted;
      localStorage.setItem("muted", muted ? "1" : "0");
    },
    sounds: { correctSound, wrongSound, popSound },
  };
})();
