(function(){
  // ---------- 11 级奶娃（二创梗图） ----------
  const LIST = [
    {k:'egg',     n:'奶蛋',      r:16},
    {k:'mouse',   n:'奶鼠',      r:21},
    {k:'wa',      n:'奶娃',      r:27},
    {k:'milktea', n:'奶茶奶娃',  r:34},
    {k:'kungfu',  n:'功夫奶娃',  r:41},
    {k:'angel',   n:'天使奶娃',  r:50},
    {k:'monk',    n:'和尚奶娃',  r:59},
    {k:'ball',    n:'抱球奶娃',  r:70},
    {k:'tongue',  n:'吐舌奶娃',  r:82},
    {k:'proud',   n:'得意奶娃',  r:94},
    {k:'dragon',  n:'奶龙',      r:108}
  ];
  const N = LIST.length, MAXLV = N - 1;
  const MEMES = ['绷不住了','抽象','？','奶娃：你礼貌吗','哈哈哈哈','奶龙来了','这合理吗','坏了','奶蛋出击','绝了','救命','又来一个','奶娃不懂','我不好吃','溜了溜了'];

  const { Engine, Composite, Bodies, Body, Events } = Matter;
  const engine = Engine.create();
  engine.gravity.y = 1.15;
  engine.gravity.scale = 0.0026;
  engine.positionIterations = 20;
  engine.velocityIterations = 10;
  engine.constraintIterations = 2;
  const world = engine.world;

  const board = document.getElementById('board');
  const ctx = board.getContext('2d');
  const nextC = document.getElementById('nextC'), nctx = nextC.getContext('2d');
  const elScore = document.getElementById('score'), elBest = document.getElementById('best');
  const elOver = document.getElementById('over'), elOverScore = document.getElementById('overScore');
  const elTip = document.getElementById('tip');

  let W = 360, H = 600, dpr = Math.min(window.devicePixelRatio || 1, 2);
  let dropY = 60, dangerY = 96;
  let fruits = [], pops = [], texts = [], walls = [];
  let score = 0, best = +(localStorage.getItem('nailong.best') || 0);
  let nextLv = randLv(), curLv = randLv(), aimX = W / 2, aiming = false, over = false;
  let aimVx = 0, lastPx = 0, lastPt = 0, lastMoveT = 0;
  let dangerTimer = 0, shakeT = 0;
  let unlocked = new Set(JSON.parse(localStorage.getItem('nailong.dex') || '[0]'));
  elBest.textContent = best;

  // 预加载贴图 + 每个等级的原型（碰撞多边形中心偏移）
  const IMG = {};
  const PROTO = [];
  LIST.forEach((f, i) => {
    const im = new Image(); im.src = 'sprites/' + f.k + '.webp?v=3'; IMG[i] = im;
    PROTO[i] = {sets: null, off: {x: 0, y: 0}};
  });

  function makeFruitBody(lv){
    const r = LIST[lv].r, key = LIST[lv].k;
    const sets = (window.SHAPES && window.SHAPES[key]) || [[[-0.5,-0.5],[0.5,-0.5],[0.5,0.5],[-0.5,0.5]]];
    const opts = { friction: 0.4, frictionStatic: 0.8, restitution: 0.02, density: 0.0012, slop: 0.003, label: 'fruit' };
    const polys = sets.map(poly => poly.map(p => ({ x: p[0] * 2 * r, y: p[1] * 2 * r })));
    let sumA = 0, cx = 0, cy = 0;
    for (const v of polys){
      const c = Matter.Vertices.centre(v);
      const A = Math.abs(Matter.Vertices.area(v, true));
      sumA += A; cx += c.x * A; cy += c.y * A;
    }
    const b = Bodies.fromVertices(0, 0, polys, opts, true, 0.01, 0.01);
    const off = { x: -(cx / sumA), y: -(cy / sumA) };
    b.plugin = { lv, born: performance.now(), merged: false, off, r };
    return b;
  }

  function randLv(){ return Math.floor(Math.random() * 5); }
  function saveDex(){ localStorage.setItem('nailong.dex', JSON.stringify([...unlocked])); }

  function resize(){
    const wrap = document.getElementById('boardWrap');
    const cw = wrap.clientWidth, ch = wrap.clientHeight;
    const ratio = cw / ch;
    if (ratio > 0.66) { W = 360; H = Math.max(480, Math.round(W / ratio)); }
    else { H = 620; W = Math.round(H * ratio); }
    board.width = Math.round(cw * dpr); board.height = Math.round(ch * dpr);
    ctx.setTransform(dpr * cw / W, 0, 0, dpr * ch / H, 0, 0);
    dropY = 46; dangerY = 84;
    buildWalls();
  }

  function buildWalls(){
    if (walls.length) Composite.remove(world, walls);
    const t = 200;
    walls = [
      Bodies.rectangle(-t / 2, H / 2, t, H * 3, { isStatic: true, friction: 0.5, restitution: 0.02 }),
      Bodies.rectangle(W + t / 2, H / 2, t, H * 3, { isStatic: true, friction: 0.5, restitution: 0.02 }),
      Bodies.rectangle(W / 2, H + t / 2 - 0.5, W + t * 2, t, { isStatic: true, friction: 0.6, restitution: 0.01 })
    ];
    Composite.add(world, walls);
  }
  window.addEventListener('resize', resize);

  function addScore(n){
    score += n; elScore.textContent = score;
    if (score > best){ best = score; localStorage.setItem('nailong.best', best); elBest.textContent = best; }
  }

  function createFruit(lv, x, y, vx){
    const b = makeFruitBody(lv);
    Body.setPosition(b, { x: x - b.plugin.off.x, y: y - b.plugin.off.y });
    Body.setVelocity(b, { x: (vx || 0) / 60, y: 0 });
    Composite.add(world, b);
    fruits.push(b);
    if (!unlocked.has(lv)) { unlocked.add(lv); saveDex(); }
    return b;
  }

  function spriteCenter(b){
    const o = b.plugin.off, a = b.angle, ca = Math.cos(a), sa = Math.sin(a);
    return { x: b.position.x + o.x * ca - o.y * sa, y: b.position.y + o.x * sa + o.y * ca };
  }

  function reset(){
    Composite.clear(world, false);
    walls = []; buildWalls();
    fruits = []; pops = []; texts = [];
    score = 0; elScore.textContent = 0;
    over = false; dangerTimer = 0; elOver.style.display = 'none';
    curLv = randLv(); nextLv = randLv(); aimX = W / 2;
    elTip.style.opacity = 1; drawNext();
  }

  function drawNext(){
    const s = nextC.width;
    nctx.clearRect(0, 0, s, s);
    drawSprite(nctx, s / 2, s / 2, s * 0.38, nextLv);
  }

  function drawSprite(c, x, y, r, lv, alpha){
    const f = LIST[lv];
    c.save();
    if (alpha !== undefined) c.globalAlpha = alpha;

    const im = IMG[lv];
    if (im && im.complete && im.naturalWidth){
      const size = r * 2.0;
      c.drawImage(im, x - size / 2, y - size / 2, size, size);
    } else {
      c.beginPath(); c.arc(x, y, r * 0.8, 0, Math.PI * 2); c.fillStyle = '#ffd45e'; c.fill();
    }
    c.restore();
  }

  // ---------- 合并 ----------
  let mergeQueue = [];
  window.__log = [];
  Events.on(engine, 'collisionStart', ev => {
    for (const pair of ev.pairs){
      if ((pair.bodyA.parent || pair.bodyA).plugin && (pair.bodyB.parent || pair.bodyB).plugin){
        const _a = pair.bodyA.parent || pair.bodyA, _b = pair.bodyB.parent || pair.bodyB; window.__log.push([_a.label, _a.plugin ? _a.plugin.lv : -1, _b.label, _b.plugin ? _b.plugin.lv : -1, _a === _b, Math.round(performance.now())]);
        if (window.__log.length > 60) window.__log.shift();
      }
      const a = pair.bodyA.parent || pair.bodyA, b = pair.bodyB.parent || pair.bodyB;
      if (!a.plugin || !b.plugin) continue;
      if (a.plugin.merged || b.plugin.merged) continue;
      if (a.plugin.lv !== b.plugin.lv) continue;
      const now = performance.now();
      if (now - a.plugin.born < 60 || now - b.plugin.born < 60) continue;
      a.plugin.merged = true; b.plugin.merged = true;
      mergeQueue.push([a, b]);
    }
  });

  function processMerges(){
    if (!mergeQueue.length) return;
    const q = mergeQueue; mergeQueue = [];
    for (const [a, b] of q){
      if (!fruits.includes(a) || !fruits.includes(b)) continue;
      const ca = spriteCenter(a), cb = spriteCenter(b);
      const mx = (ca.x + cb.x) / 2, my = (ca.y + cb.y) / 2;
      const lv = a.plugin.lv;
      Composite.remove(world, a); Composite.remove(world, b);
      fruits = fruits.filter(x => x !== a && x !== b);
      if (lv === MAXLV){
        addScore(1000);
        if (window.SFX) SFX.big();
        pops.push({x: mx, y: my, r: LIST[lv].r, t: performance.now(), big: true});
        texts.push({x: mx, y: my - 20, s: '双奶龙！+1000', t: performance.now()});
        shakeT = 0.35; continue;
      }
      const nx = lv + 1;
      const yy = Math.min(my, H - LIST[nx].r - 4);
      const nf = createFruit(nx, mx, yy, 0);
      Body.setVelocity(nf, { x: (a.velocity.x + b.velocity.x) * 0.15, y: Math.min(0, (a.velocity.y + b.velocity.y) * 0.15) });
      nf.plugin.born = performance.now() - 500;
      addScore((nx + 1) * 2);
      if (window.SFX) (nx >= 8 ? SFX.big() : SFX.merge(nx));
      pops.push({x: mx, y: my, r: LIST[nx].r, t: performance.now()});
      texts.push({x: mx, y: my - 10, s: (Math.random() < 0.55 ? LIST[nx].n : MEMES[(Math.random() * MEMES.length) | 0]), t: performance.now()});
      if (nx >= 6) shakeT = Math.max(shakeT, 0.18);
    }
  }

  function gameOver(){
    over = true;
    if (window.SFX) SFX.over();
    elOverScore.textContent = '得分 ' + score + '　最高 ' + best;
    elOver.style.display = 'flex';
  }

  // ---------- 输入 ----------
  function pointerX(e){
    const rect = board.getBoundingClientRect();
    const cx = (e.touches ? e.touches[0].clientX : e.clientX);
    const px = (cx - rect.left) / rect.width * W;
    const r = LIST[curLv].r;
    return Math.min(Math.max(px, r), W - r);
  }
  function onDown(e){ if (over) return; aiming = true; aimX = pointerX(e); aimVx = 0; lastPx = aimX; lastPt = performance.now(); lastMoveT = lastPt; elTip.style.opacity = 0; e.preventDefault(); }
  function onMove(e){
    if (!aiming || over) return;
    const px = pointerX(e); const now = performance.now();
    const dt = Math.max(8, now - lastPt);
    const inst = (px - lastPx) / (dt / 1000);
    aimVx = aimVx * 0.65 + inst * 0.35;
    lastPx = px; lastPt = now; lastMoveT = now; aimX = px;
    e.preventDefault();
  }
  function onUp(){ if (!aiming || over) return; aiming = false; drop(); }
  function drop(){
    const r = LIST[curLv].r;
    const fresh = (performance.now() - lastMoveT) < 160;
    const vx = fresh ? Math.max(-220, Math.min(220, aimVx * 0.34)) : 0;
    createFruit(curLv, Math.min(Math.max(aimX, r), W - r), dropY, vx);
    if (window.SFX) SFX.drop();
    aimVx = 0;
    curLv = nextLv; nextLv = randLv(); drawNext();
    aimX = Math.min(Math.max(aimX, LIST[curLv].r), W - LIST[curLv].r);
  }

  board.addEventListener('touchstart', onDown, {passive:false});
  board.addEventListener('touchmove', onMove, {passive:false});
  board.addEventListener('touchend', onUp, {passive:false});
  board.addEventListener('mousedown', onDown);
  window.addEventListener('mousemove', onMove);
  window.addEventListener('mouseup', onUp);
  window.addEventListener('keydown', e => {
    if (over) return;
    const r = LIST[curLv].r;
    if (e.key === 'ArrowLeft'){ aimX = Math.max(r, aimX - 14); elTip.style.opacity = 0; }
    if (e.key === 'ArrowRight'){ aimX = Math.min(W - r, aimX + 14); elTip.style.opacity = 0; }
    if (e.key === ' ' || e.key === 'ArrowDown'){ e.preventDefault(); elTip.style.opacity = 0; drop(); }
  });
  document.getElementById('btnNew').addEventListener('click', () => { if (window.SFX) SFX.click(); reset(); });
  document.getElementById('btnAgain').addEventListener('click', () => { if (window.SFX) SFX.click(); reset(); });
  (function(){
    const bm = document.getElementById('btnMute');
    if (!bm) return;
    const paint = () => { bm.textContent = (window.SFX && SFX.muted) ? '🔇' : '🔊'; bm.style.opacity = (window.SFX && SFX.muted) ? '.55' : '1'; };
    paint();
    bm.addEventListener('click', () => { if (window.SFX) SFX.toggle(); paint(); });
  })();

  // ---------- 图鉴 ----------
  const dex = document.getElementById('dex'), dexGrid = document.getElementById('dexGrid'), dexCount = document.getElementById('dexCount');
  function renderDex(){
    dexGrid.innerHTML = '';
    LIST.forEach((f, i) => {
      const d = document.createElement('div');
      d.className = 'dx' + (unlocked.has(i) ? '' : ' lock');
      d.innerHTML = '<img src="sprites/' + f.k + '.webp?v=3"><span>' + (unlocked.has(i) ? f.n : '???') + '</span>';
      dexGrid.appendChild(d);
    });
    dexCount.textContent = unlocked.size + '/' + N;
  }
  document.getElementById('btnDex').addEventListener('click', () => { renderDex(); dex.style.display = 'flex'; });
  document.getElementById('dexClose').addEventListener('click', () => { dex.style.display = 'none'; });
  dex.addEventListener('click', e => { if (e.target === dex) dex.style.display = 'none'; });

  // ---------- 渲染 ----------
  function render(){
    ctx.save();
    if (shakeT > 0){ const s = shakeT * 10; ctx.translate((Math.random() - .5) * s, (Math.random() - .5) * s); }
    ctx.clearRect(-20, -20, W + 40, H + 40);
    ctx.save(); ctx.setLineDash([8, 8]); ctx.strokeStyle = 'rgba(230,120,80,.45)'; ctx.lineWidth = 2;
    ctx.beginPath(); ctx.moveTo(0, dangerY); ctx.lineTo(W, dangerY); ctx.stroke(); ctx.restore();

    for (const p of pops){
      const t = (performance.now() - p.t) / 500;
      ctx.save(); ctx.globalAlpha = Math.max(0, 1 - t);
      ctx.beginPath(); ctx.arc(p.x, p.y, p.r * (0.9 + t * 0.9), 0, Math.PI * 2);
      ctx.strokeStyle = p.big ? '#ffcf3f' : 'rgba(255,170,60,.9)'; ctx.lineWidth = 4 + (p.big ? 4 : 0); ctx.stroke();
      ctx.restore();
    }

    for (const b of fruits){
      const c = spriteCenter(b);
      ctx.save();
      ctx.translate(c.x, c.y);
      ctx.rotate(b.angle);
      drawSprite(ctx, 0, 0, LIST[b.plugin.lv].r, b.plugin.lv);
      ctx.restore();
      if (window.__showPoly){
        ctx.save(); ctx.strokeStyle = 'rgba(255,0,0,.9)'; ctx.lineWidth = 1.2;
        for (let k = 1; k < b.parts.length; k++){
          const part = b.parts[k];
          ctx.beginPath();
          part.vertices.forEach((v, idx) => idx ? ctx.lineTo(v.x, v.y) : ctx.moveTo(v.x, v.y));
          ctx.closePath(); ctx.stroke();
        }
        ctx.restore();
      }
    }

    for (const t of texts){
      const k = (performance.now() - t.t) / 900;
      ctx.save();
      ctx.globalAlpha = Math.max(0, 1 - k);
      ctx.font = 'bold 16px -apple-system,"PingFang SC",sans-serif';
      ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
      ctx.lineWidth = 4; ctx.strokeStyle = 'rgba(255,255,255,.9)';
      ctx.strokeText(t.s, t.x, t.y - k * 26);
      ctx.fillStyle = '#a3541a';
      ctx.fillText(t.s, t.x, t.y - k * 26);
      ctx.restore();
    }

    if (!over){
      const r = LIST[curLv].r;
      const x = Math.min(Math.max(aimX, r), W - r);
      ctx.save(); ctx.setLineDash([4, 8]); ctx.strokeStyle = 'rgba(120,80,30,.24)'; ctx.lineWidth = 2;
      const pvx = ((performance.now() - lastMoveT) < 160) ? Math.max(-220, Math.min(220, aimVx * 0.34)) : 0;
      ctx.beginPath();
      ctx.moveTo(x, dropY + r * 0.6);
      for (let t = 0.06; t <= 0.6; t += 0.06){
        const px2 = Math.min(Math.max(x + pvx * t, r), W - r);
        const py2 = dropY + r * 0.6 + 60 * t + 0.5 * 2200 * t * t;
        ctx.lineTo(px2, Math.min(py2, H - 2));
      }
      ctx.stroke(); ctx.restore();
      drawSprite(ctx, x, dropY, r, curLv, 0.95);
    }
    ctx.restore();
  }

  // ---------- 主循环 ----------
  let last = performance.now(), acc = 0;
  const FIXED = 1 / 60;
  function loop(now){
    const dtReal = Math.min(0.05, (now - last) / 1000); last = now; acc += dtReal;
    if (aiming && (now - lastMoveT) > 120) aimVx *= 0.75;
    let guard = 0;
    while (acc >= FIXED && guard < 5){
      Engine.update(engine, FIXED * 1000);
      processMerges();
      // 限速，避免合成时重叠被弹飞
      for (const b of fruits){
        const v = b.velocity;
        const sp = Math.hypot(v.x, v.y);
        if (sp > 16) Body.setVelocity(b, { x: v.x * 16 / sp, y: v.y * 16 / sp });
      }
      acc -= FIXED; guard++;
    }
    if (acc > 0.2) acc = 0;
    // 警戒线
    if (!over){
      let above = false;
      const nowT = performance.now();
      for (const b of fruits){
        if (nowT - b.plugin.born < 900) continue;
        if (b.bounds.min.y < dangerY){
          above = true;
          if (!window.__log2) window.__log2 = [];
          if (window.__log2.length < 20 && (!window.__log2.length || nowT - window.__log2[window.__log2.length-1].t > 300))
            window.__log2.push({t: Math.round(nowT), lv: b.plugin.lv, minY: Math.round(b.bounds.min.y), y: Math.round(b.position.y)});
          break;
        }
      }
      dangerTimer = above ? dangerTimer + dtReal : Math.max(0, dangerTimer - dtReal * 2);
      if (dangerTimer > 1.6) gameOver();
    }
    pops = pops.filter(p => (performance.now() - p.t) < 500);
    texts = texts.filter(t => (performance.now() - t.t) < 900);
    if (shakeT > 0) shakeT = Math.max(0, shakeT - dtReal);
    render();
    requestAnimationFrame(loop);
  }

  window.__xg = function(){
    return { n: fruits.length, score: score, over: over, dt: +dangerTimer.toFixed(2), lvs: fruits.map(b => b.plugin.lv), W: W, H: H };
  };
  window.__dropAt = function(x){ aimX = x; drop(); };
  window.__spawn = function(lv, x, y){ const b = createFruit(lv, x, y, 0); b.plugin.born = performance.now() - 1000; return !!b; };
  window.__clear = function(){ reset(); window.__log = []; };
  window.__danger = function(v){ dangerY = v; };
  window.__pairs = function(){
    const out = [];
    for (const pr of engine.pairs.list){
      if (!pr.isActive) continue;
      const A = pr.bodyA.parent || pr.bodyA, B = pr.bodyB.parent || pr.bodyB;
      if (!A.plugin || !B.plugin) continue;
      out.push([A.plugin.lv, B.plugin.lv, +(pr.collision.depth || 0).toFixed(1)]);
    }
    return out;
  };
  window.__contacts = function(){
    const res = [];
    for (let i = 0; i < fruits.length; i++) for (let j = i + 1; j < fruits.length; j++){
      const c = Matter.Collision.collides(fruits[i], fruits[j]);
      if (c && c.collided) res.push([i, j, Math.round(c.depth || 0)]);
    }
    return res;
  };
  window.__world = function(){ const bs = Composite.allBodies(engine.world); return {count: bs.length, labels: bs.map(b => b.label + ':' + (b.plugin ? b.plugin.lv : '-') + ':' + (b.isStatic ? 'S' : 'D') + '@' + Math.round(b.position.y))}; };
  window.__inspect = function(){ return fruits.map(b => ({lv:b.plugin.lv, pos:{x:+b.position.x.toFixed(1),y:+b.position.y.toFixed(1)}, off:b.plugin.off, bounds:{minY:+b.bounds.min.y.toFixed(1), maxY:+b.bounds.max.y.toFixed(1), minX:+b.bounds.min.x.toFixed(1), maxX:+b.bounds.max.x.toFixed(1)}, parts:b.parts.length})); };
  window.__dump = function(){
    return fruits.map(b => {
      const c = spriteCenter(b);
      return { x: +c.x.toFixed(1), y: +c.y.toFixed(1), r: LIST[b.plugin.lv].r, lv: b.plugin.lv,
               vx: +b.velocity.x.toFixed(2), vy: +b.velocity.y.toFixed(2), ang: +b.angle.toFixed(2), spin: +b.angularVelocity.toFixed(3),
               minY: +b.bounds.min.y.toFixed(1), maxY: +b.bounds.max.y.toFixed(1), px: +b.position.x.toFixed(1), py: +b.position.y.toFixed(1), offy: +b.plugin.off.y.toFixed(1) };
    });
  };

  resize(); reset(); requestAnimationFrame(loop);
})();
