/* 合成大奶娃 · 音效（奶龙原声梗音，素材取自哔哩哔哩奶龙笑声视频，裁成 0.3–3s 本地 mp3） */
(function(){
  const BASE = 'sfx/';
  const NAMES = ['laugh', 'haha', 'giggle', 'wow', 'hei', 'en', 'aiya'];
  const MUTE_KEY = 'nailong.mute';
  let ctx = null, master = null, muted = false, loaded = false;
  const bufs = {};
  try { muted = localStorage.getItem(MUTE_KEY) === '1'; } catch(e){}

  function ensure(){
    if (!ctx){
      const AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return null;
      try {
        ctx = new AC();
        master = ctx.createGain();
        master.gain.value = 0.8;
        master.connect(ctx.destination);
      } catch(e){ ctx = null; return null; }
    }
    if (ctx.state === 'suspended'){ try { ctx.resume(); } catch(e){} }
    return ctx;
  }

  function loadAll(){
    if (loaded) return;
    const c = ensure(); if (!c) return;
    loaded = true;
    NAMES.forEach(function(n){
      fetch(BASE + n + '.mp3').then(function(r){ return r.arrayBuffer(); })
        .then(function(ab){ return c.decodeAudioData(ab); })
        .then(function(b){ bufs[n] = b; })
        .catch(function(){});
    });
  }

  function voice(name, opt){
    opt = opt || {};
    const c = ensure(); if (!c || muted) return;
    const buf = bufs[name];
    if (!buf) return;   // 还没解码完就跳过（不做本地合成）
    const src = c.createBufferSource();
    src.buffer = buf;
    src.playbackRate.value = opt.rate || 1;
    const g = c.createGain();
    g.gain.value = opt.gain == null ? 0.55 : opt.gain;
    src.connect(g); g.connect(master);
    src.start(c.currentTime + (opt.delay || 0));
  }

  const SFX = {
    get muted(){ return muted; },
    get ready(){ return loaded; },
    unlock(){ ensure(); loadAll(); },
    toggle(){
      muted = !muted;
      try { localStorage.setItem(MUTE_KEY, muted ? '1' : '0'); } catch(e){}
      if (!muted) voice('en', { rate: 1.1, gain: 0.45 });
      return muted;
    },
    click(){ voice('en', { rate: 1.0, gain: 0.4, fallback: 700 }); },
    drop(){ voice('hei', { rate: 1.18, gain: 0.42, fallback: 460 }); },
    merge(lv){
      const r = 0.88 + Math.min(lv, 11) * 0.055;   // 等级越高越尖（变调）
      const name = (Math.random() < 0.3) ? 'giggle' : 'haha';
      voice(name, { rate: r, gain: 0.5 });
    },
    big(){   // 双奶龙 / 大合成：捧腹大笑 + 哇
      voice('laugh', { rate: 1.0, gain: 0.62 });
      voice('wow', { rate: 1.05, gain: 0.45, delay: 0.06 });
    },
    over(){ voice('aiya', { rate: 0.95, gain: 0.55 }); },
    win(){ voice('laugh', { rate: 1.06, gain: 0.7 }); }
  };
  window.SFX = SFX;

  // 首次交互时解锁音频（移动端必须由用户手势触发）
  function unlockOnce(){
    SFX.unlock();
    window.removeEventListener('pointerdown', unlockOnce);
    window.removeEventListener('touchstart', unlockOnce);
    window.removeEventListener('keydown', unlockOnce);
  }
  window.addEventListener('pointerdown', unlockOnce, { passive: true });
  window.addEventListener('touchstart', unlockOnce, { passive: true });
  window.addEventListener('keydown', unlockOnce);
  // 提前预热（浏览器允许的话）
  try { loadAll(); } catch(e){}
})();
