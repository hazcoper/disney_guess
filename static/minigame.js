"use strict";

/** The loading screen's mini game: catch falling popcorn in a bucket. */
const minigame = (() => {
  const canvas = document.getElementById("minigame");
  const scoreText = document.getElementById("snack-score");
  const bestText = document.getElementById("snack-best");
  const ctx = canvas.getContext("2d");
  const BUCKET = { width: 84, height: 72 };
  const KEY_SPEED = 620;
  const KEYS = { ArrowLeft: -1, a: -1, ArrowRight: 1, d: 1 };

  let running = false;
  let frame, before, width, height;
  let x, pieces, puffs, held, score, best, untilNext, played, shake;

  function resize() {
    const scale = Math.min(devicePixelRatio || 1, 2);
    width = canvas.clientWidth;
    height = canvas.clientHeight;
    canvas.width = width * scale;
    canvas.height = height * scale;
    ctx.setTransform(scale, 0, 0, scale, 0, 0);
    moveTo(x);
  }

  function moveTo(next) {
    x = Math.min(Math.max(next, BUCKET.width / 2), Math.max(width - BUCKET.width / 2, BUCKET.width / 2));
  }

  function showScore() {
    scoreText.textContent = score;
    bestText.textContent = best ? `Best ${best}` : "";
  }

  function drop() {
    pieces.push({
      x: 24 + Math.random() * (width - 48),
      y: -20,
      speed: height * (0.38 + Math.random() * 0.18) * (1 + Math.min(played / 40, 0.8)),
      sway: Math.random() * Math.PI * 2,
      angle: Math.random() * Math.PI * 2,
      spin: (Math.random() - 0.5) * 5,
      burnt: Math.random() < 0.2,
    });
  }

  function caught(piece) {
    score = Math.max(score + (piece.burnt ? -3 : 1), 0);
    if (piece.burnt) shake = 0.3;
    else effects.pop();
    if (score > best) {
      best = score;
      localStorage.setItem("popcorn", best);
    }
    puffs.push({ x: piece.x, y: piece.y, life: 1, text: piece.burnt ? "-3" : "+1", burnt: piece.burnt });
    showScore();
  }

  function update(dt) {
    played += dt;
    if (held.size) {
      let direction = 0;
      for (const key of held) direction += KEYS[key];
      moveTo(x + Math.sign(direction) * KEY_SPEED * dt);
    }
    untilNext -= dt;
    if (untilNext <= 0) {
      drop();
      untilNext = Math.max(0.55 - played * 0.008, 0.25);
    }
    const rim = height - BUCKET.height - 10;
    pieces = pieces.filter((p) => {
      const previous = p.y;
      p.y += p.speed * dt;
      p.angle += p.spin * dt;
      p.x += Math.sin(played * 2 + p.sway) * 22 * dt;
      if (previous <= rim && p.y > rim && Math.abs(p.x - x) < BUCKET.width / 2 + 10) {
        caught(p);
        return false;
      }
      return p.y < height + 30;
    });
    for (const puff of puffs) { puff.life -= dt * 1.6; puff.y -= 45 * dt; }
    puffs = puffs.filter((puff) => puff.life > 0);
    shake = Math.max(shake - dt, 0);
  }

  function circle(cx, cy, r, color) {
    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.arc(cx, cy, r, 0, Math.PI * 2);
    ctx.fill();
  }

  function drawPiece({ x: px, y: py, angle, burnt }) {
    const [light, dark] = burnt ? ["#1c1210", "#ff7a3d"] : ["#fff8e1", "#ffd978"];
    ctx.save();
    ctx.translate(px, py);
    ctx.rotate(angle);
    if (burnt) { ctx.shadowColor = "#ff7a3d"; ctx.shadowBlur = 14; }
    circle(-7, -3, 9, light);
    circle(7, -4, 8, light);
    circle(0, 7, 9, light);
    circle(0, 0, 5, dark);
    ctx.restore();
  }

  function drawBucket() {
    const top = height - BUCKET.height - 10;
    const half = BUCKET.width / 2;
    const base = half * 0.74;
    ctx.save();
    ctx.translate(x + Math.sin(shake * 60) * shake * 25, top);
    for (let i = 0; i < 5; i++) circle(-half + 12 + i * (BUCKET.width - 24) / 4, -2 - (i % 2) * 6, 12, "#fff8e1");
    ctx.beginPath();
    ctx.moveTo(-half, 0);
    ctx.lineTo(half, 0);
    ctx.lineTo(base, BUCKET.height);
    ctx.lineTo(-base, BUCKET.height);
    ctx.closePath();
    ctx.fillStyle = "#fff";
    ctx.fill();
    ctx.fillStyle = "#e8384f";
    for (let i = 0; i < 7; i += 2) {
      const at = (t, w) => -w + (2 * w * t) / 7;
      ctx.beginPath();
      ctx.moveTo(at(i, half), 0);
      ctx.lineTo(at(i + 1, half), 0);
      ctx.lineTo(at(i + 1, base), BUCKET.height);
      ctx.lineTo(at(i, base), BUCKET.height);
      ctx.fill();
    }
    ctx.restore();
  }

  function draw() {
    ctx.clearRect(0, 0, width, height);
    pieces.forEach(drawPiece);
    drawBucket();
    ctx.font = "700 20px 'Avenir Next', 'Segoe UI', system-ui, sans-serif";
    ctx.textAlign = "center";
    for (const puff of puffs) {
      ctx.globalAlpha = puff.life;
      ctx.fillStyle = puff.burnt ? "#ff8f8f" : "#ffc94d";
      ctx.fillText(puff.text, puff.x, puff.y);
    }
    ctx.globalAlpha = 1;
  }

  function step(now) {
    const dt = Math.min((now - before) / 1000, 0.05);
    before = now;
    update(dt);
    draw();
    frame = requestAnimationFrame(step);
  }

  const onPointer = (e) => moveTo(e.clientX - canvas.getBoundingClientRect().left);
  const keyName = (e) => (e.key.length === 1 ? e.key.toLowerCase() : e.key);
  function onKeyDown(e) {
    if (!(keyName(e) in KEYS)) return;
    e.preventDefault();
    held.add(keyName(e));
  }
  const onKeyUp = (e) => held.delete(keyName(e));
  const onBlur = () => held.clear();

  return {
    /** Safe to call repeatedly; the canvas must be visible. */
    start() {
      if (running) return;
      running = true;
      pieces = []; puffs = []; held = new Set();
      score = played = untilNext = shake = 0;
      best = Number(localStorage.getItem("popcorn")) || 0;
      x = canvas.clientWidth / 2;
      resize();
      showScore();
      addEventListener("resize", resize);
      addEventListener("keydown", onKeyDown);
      addEventListener("keyup", onKeyUp);
      addEventListener("blur", onBlur);
      canvas.addEventListener("pointermove", onPointer);
      canvas.addEventListener("pointerdown", onPointer);
      before = performance.now();
      frame = requestAnimationFrame(step);
    },
    stop() {
      if (!running) return;
      running = false;
      cancelAnimationFrame(frame);
      removeEventListener("resize", resize);
      removeEventListener("keydown", onKeyDown);
      removeEventListener("keyup", onKeyUp);
      removeEventListener("blur", onBlur);
      canvas.removeEventListener("pointermove", onPointer);
      canvas.removeEventListener("pointerdown", onPointer);
    },
  };
})();
