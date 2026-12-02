import * as THREE from 'https://cdn.jsdelivr.net/npm/three@0.170.0/build/three.module.min.js';

(function initDeepSpace() {
  const canvas = document.getElementById('space-canvas');
  if (!canvas) return;

  const isSubtle = canvas.dataset.mode === 'subtle';
  const prefersReducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  let renderer;
  try {
    renderer = new THREE.WebGLRenderer({
      canvas,
      antialias: true,
      alpha: true,
      powerPreference: 'high-performance',
    });
  } catch (err) {
    // WebGL unavailable — keep static media/space.jpg fallback visible
    return;
  }

  const MAX_DPR = Math.min(window.devicePixelRatio || 1, 2);
  renderer.setPixelRatio(MAX_DPR);
  renderer.setSize(window.innerWidth, window.innerHeight, false);
  renderer.setClearColor(0x000000, 0);

  const scene = new THREE.Scene();

  const camera = new THREE.PerspectiveCamera(
    62,
    window.innerWidth / window.innerHeight,
    1,
    2400
  );
  camera.position.set(0, 0, 0);

  // Deep-space star temperature palette harmonizing with the cyan-dark space and amber quote
  const STAR_PALETTE = [
    new THREE.Color(0xf4faff), // crisp starlight white
    new THREE.Color(0xd9f0ff), // cool ice white
    new THREE.Color(0x9bdcff), // pale sci-fi cyan-blue
    new THREE.Color(0x78c7db), // deep space teal
    new THREE.Color(0xffd09b), // warm distant amber accent
  ];

  function pickStarColor() {
    const r = Math.random();
    if (r < 0.46) return STAR_PALETTE[0];
    if (r < 0.70) return STAR_PALETTE[1];
    if (r < 0.86) return STAR_PALETTE[2];
    if (r < 0.94) return STAR_PALETTE[3];
    return STAR_PALETTE[4];
  }

  // ---------------------------------------------------------------------------
  // Layer 1: Deep Far-Field Starfield (rich twinkling stars drifting forward)
  // ---------------------------------------------------------------------------
  const FAR_COUNT = isSubtle
    ? (window.innerWidth < 768 ? 1200 : 2200)
    : (window.innerWidth < 768 ? 2000 : 3800);
  const FAR_DEPTH = 1900;
  const FAR_SPREAD = 1550;

  const farPositions = new Float32Array(FAR_COUNT * 3);
  const farColors = new Float32Array(FAR_COUNT * 3);
  const farSizes = new Float32Array(FAR_COUNT);
  const farPhases = new Float32Array(FAR_COUNT);

  function resetFarStar(i, randomZ) {
    const i3 = i * 3;
    farPositions[i3] = (Math.random() - 0.5) * FAR_SPREAD * 2;
    farPositions[i3 + 1] = (Math.random() - 0.5) * FAR_SPREAD * 1.45;
    farPositions[i3 + 2] = randomZ
      ? -Math.random() * FAR_DEPTH - 20
      : -FAR_DEPTH - Math.random() * 200;
  }

  for (let i = 0; i < FAR_COUNT; i++) {
    resetFarStar(i, true);
    const col = pickStarColor();
    const i3 = i * 3;
    farColors[i3] = col.r;
    farColors[i3 + 1] = col.g;
    farColors[i3 + 2] = col.b;
    // Realistic astronomical magnitude distribution: many tiny pinpoints, fewer bright stars
    farSizes[i] = 1.6 + Math.pow(Math.random(), 2.6) * 4.4;
    farPhases[i] = Math.random() * Math.PI * 2;
  }

  const farGeo = new THREE.BufferGeometry();
  farGeo.setAttribute('position', new THREE.BufferAttribute(farPositions, 3));
  farGeo.setAttribute('aColor', new THREE.BufferAttribute(farColors, 3));
  farGeo.setAttribute('aSize', new THREE.BufferAttribute(farSizes, 1));
  farGeo.setAttribute('aPhase', new THREE.BufferAttribute(farPhases, 1));

  const farMat = new THREE.ShaderMaterial({
    transparent: true,
    depthWrite: false,
    blending: THREE.AdditiveBlending,
    uniforms: {
      uTime: { value: 0 },
      uPixelRatio: { value: MAX_DPR },
      uDepth: { value: FAR_DEPTH },
    },
    vertexShader: `
      attribute vec3 aColor;
      attribute float aSize;
      attribute float aPhase;

      uniform float uTime;
      uniform float uPixelRatio;
      uniform float uDepth;

      varying vec3 vColor;
      varying float vAlpha;

      void main() {
        vec4 mvPosition = modelViewMatrix * vec4(position, 1.0);
        float dist = -mvPosition.z;

        float farFade = 1.0 - smoothstep(uDepth * 0.58, uDepth, dist);
        float nearFade = smoothstep(10.0, 110.0, dist);
        float twinkle = 0.76 + 0.24 * sin(uTime * 1.35 + aPhase);

        vColor = aColor;
        vAlpha = farFade * nearFade * twinkle * 0.95;

        float pointSize = aSize * uPixelRatio * (420.0 / max(dist, 24.0));
        gl_PointSize = clamp(pointSize, 1.25, 22.0);
        gl_Position = projectionMatrix * mvPosition;
      }
    `,
    fragmentShader: `
      varying vec3 vColor;
      varying float vAlpha;

      void main() {
        vec2 uv = gl_PointCoord - vec2(0.5);
        float d = length(uv);
        if (d > 0.5) discard;

        float core = exp(-d * d * 26.0);
        float halo = exp(-d * d * 7.5) * 0.42;
        float edgeFade = 1.0 - smoothstep(0.32, 0.5, d);

        gl_FragColor = vec4(vColor, (core + halo) * edgeFade * vAlpha);
      }
    `,
  });

  const farStars = new THREE.Points(farGeo, farMat);
  scene.add(farStars);

  // ---------------------------------------------------------------------------
  // Layer 2: Calm Streaming Particles (3D radial streak tails + glowing heads)
  // ---------------------------------------------------------------------------
  const STREAK_COUNT = isSubtle
    ? (window.innerWidth < 768 ? 110 : 190)
    : (window.innerWidth < 768 ? 300 : 540);
  const STREAK_DEPTH = 1500;

  const streakSpeeds = new Float32Array(STREAK_COUNT);
  const streakLengths = new Float32Array(STREAK_COUNT);
  const streakX = new Float32Array(STREAK_COUNT);
  const streakY = new Float32Array(STREAK_COUNT);
  const streakZ = new Float32Array(STREAK_COUNT);

  const linePositions = new Float32Array(STREAK_COUNT * 2 * 3);
  const lineColors = new Float32Array(STREAK_COUNT * 2 * 3);
  const lineProgress = new Float32Array(STREAK_COUNT * 2);

  const headPositions = new Float32Array(STREAK_COUNT * 3);
  const headColors = new Float32Array(STREAK_COUNT * 3);
  const headSizes = new Float32Array(STREAK_COUNT);

  function resetStreak(i, randomZ) {
    // Polar distribution with a gentle clearance right on the camera axis
    const angle = Math.random() * Math.PI * 2;
    const radius = 26 + Math.pow(Math.random(), 0.76) * 580;
    streakX[i] = Math.cos(angle) * radius * 1.3;
    streakY[i] = Math.sin(angle) * radius * 0.92;
    streakZ[i] = randomZ
      ? -Math.random() * STREAK_DEPTH - 25
      : -STREAK_DEPTH - Math.random() * 220;
    streakSpeeds[i] = 0.72 + Math.random() * 0.78;
    streakLengths[i] = 42 + Math.random() * 64;
  }

  for (let i = 0; i < STREAK_COUNT; i++) {
    resetStreak(i, true);

    const col = pickStarColor();
    const l6 = i * 6;
    // Tail vertex (0) and Head vertex (1)
    lineColors[l6] = col.r * 0.65;
    lineColors[l6 + 1] = col.g * 0.85;
    lineColors[l6 + 2] = col.b;
    lineColors[l6 + 3] = col.r;
    lineColors[l6 + 4] = col.g;
    lineColors[l6 + 5] = col.b;

    lineProgress[i * 2] = 0.0;
    lineProgress[i * 2 + 1] = 1.0;

    const h3 = i * 3;
    headColors[h3] = col.r;
    headColors[h3 + 1] = col.g;
    headColors[h3 + 2] = col.b;
    headSizes[i] = 2.4 + Math.random() * 2.8;
  }

  function syncStreakBuffers() {
    for (let i = 0; i < STREAK_COUNT; i++) {
      const x = streakX[i];
      const y = streakY[i];
      const z = streakZ[i];

      const proximity = THREE.MathUtils.clamp(1.0 - (-z / STREAK_DEPTH), 0.18, 1.0);
      const tailLen = streakLengths[i] * (0.45 + proximity * 1.25);

      const l6 = i * 6;
      // Tail (deeper into space, pointing back to the vanishing point)
      linePositions[l6] = x;
      linePositions[l6 + 1] = y;
      linePositions[l6 + 2] = z - tailLen;
      // Head (leading tip flying toward viewer)
      linePositions[l6 + 3] = x;
      linePositions[l6 + 4] = y;
      linePositions[l6 + 5] = z;

      const h3 = i * 3;
      headPositions[h3] = x;
      headPositions[h3 + 1] = y;
      headPositions[h3 + 2] = z;
    }
  }

  syncStreakBuffers();

  const lineGeo = new THREE.BufferGeometry();
  lineGeo.setAttribute('position', new THREE.BufferAttribute(linePositions, 3));
  lineGeo.setAttribute('aColor', new THREE.BufferAttribute(lineColors, 3));
  lineGeo.setAttribute('aProgress', new THREE.BufferAttribute(lineProgress, 1));

  const lineMat = new THREE.ShaderMaterial({
    transparent: true,
    depthWrite: false,
    blending: THREE.AdditiveBlending,
    uniforms: {
      uDepth: { value: STREAK_DEPTH },
    },
    vertexShader: `
      attribute vec3 aColor;
      attribute float aProgress;

      uniform float uDepth;

      varying vec3 vColor;
      varying float vAlpha;

      void main() {
        vec4 mvPosition = modelViewMatrix * vec4(position, 1.0);
        float dist = -mvPosition.z;

        float farFade = 1.0 - smoothstep(uDepth * 0.5, uDepth, dist);
        float nearFade = smoothstep(10.0, 100.0, dist);
        // Smooth luminous taper from bright leading head to invisible tail
        float tailFade = pow(aProgress, 1.65);

        vColor = aColor;
        vAlpha = farFade * nearFade * tailFade * 0.78;

        gl_Position = projectionMatrix * mvPosition;
      }
    `,
    fragmentShader: `
      varying vec3 vColor;
      varying float vAlpha;

      void main() {
        gl_FragColor = vec4(vColor, vAlpha);
      }
    `,
  });

  const streakLines = new THREE.LineSegments(lineGeo, lineMat);
  scene.add(streakLines);

  const headGeo = new THREE.BufferGeometry();
  headGeo.setAttribute('position', new THREE.BufferAttribute(headPositions, 3));
  headGeo.setAttribute('aColor', new THREE.BufferAttribute(headColors, 3));
  headGeo.setAttribute('aSize', new THREE.BufferAttribute(headSizes, 1));

  const headMat = new THREE.ShaderMaterial({
    transparent: true,
    depthWrite: false,
    blending: THREE.AdditiveBlending,
    uniforms: {
      uPixelRatio: { value: MAX_DPR },
      uDepth: { value: STREAK_DEPTH },
    },
    vertexShader: `
      attribute vec3 aColor;
      attribute float aSize;

      uniform float uPixelRatio;
      uniform float uDepth;

      varying vec3 vColor;
      varying float vAlpha;

      void main() {
        vec4 mvPosition = modelViewMatrix * vec4(position, 1.0);
        float dist = -mvPosition.z;

        float farFade = 1.0 - smoothstep(uDepth * 0.5, uDepth, dist);
        float nearFade = smoothstep(10.0, 95.0, dist);

        vColor = aColor;
        vAlpha = farFade * nearFade * 0.95;

        float pointSize = aSize * uPixelRatio * (410.0 / max(dist, 24.0));
        gl_PointSize = clamp(pointSize, 1.8, 24.0);
        gl_Position = projectionMatrix * mvPosition;
      }
    `,
    fragmentShader: `
      varying vec3 vColor;
      varying float vAlpha;

      void main() {
        vec2 uv = gl_PointCoord - vec2(0.5);
        float d = length(uv);
        if (d > 0.5) discard;

        float core = exp(-d * d * 32.0);
        float glow = exp(-d * d * 8.0) * 0.52;
        float edgeFade = 1.0 - smoothstep(0.32, 0.5, d);
        gl_FragColor = vec4(vColor, (core + glow) * edgeFade * vAlpha);
      }
    `,
  });

  const streakHeads = new THREE.Points(headGeo, headMat);
  scene.add(streakHeads);

  // ---------------------------------------------------------------------------
  // Layer 3: Organic Volumetric Cosmic Nebula Mist (true Gaussian FBM shader,
  // zero visible circular edges)
  // ---------------------------------------------------------------------------
  const nebulaPlaneGeo = new THREE.PlaneGeometry(1, 1);

  function createNebulaMaterial(colorA, colorB, seed) {
    return new THREE.ShaderMaterial({
      transparent: true,
      depthWrite: false,
      blending: THREE.AdditiveBlending,
      uniforms: {
        uColorA: { value: new THREE.Color(colorA) },
        uColorB: { value: new THREE.Color(colorB) },
        uSeed: { value: seed },
        uOpacity: { value: 0 },
      },
      vertexShader: `
        varying vec2 vUv;
        void main() {
          vUv = uv;
          gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
        }
      `,
      fragmentShader: `
        uniform vec3 uColorA;
        uniform vec3 uColorB;
        uniform float uSeed;
        uniform float uOpacity;

        varying vec2 vUv;

        float hash(vec2 p) {
          p = fract(p * vec2(123.34, 456.21));
          p += dot(p, p + 45.32);
          return fract(p.x * p.y);
        }

        float noise(vec2 p) {
          vec2 i = floor(p);
          vec2 f = fract(p);
          f = f * f * (3.0 - 2.0 * f);
          float a = hash(i);
          float b = hash(i + vec2(1.0, 0.0));
          float c = hash(i + vec2(0.0, 1.0));
          float d = hash(i + vec2(1.0, 1.0));
          return mix(mix(a, b, f.x), mix(c, d, f.x), f.y);
        }

        float fbm(vec2 p) {
          float v = 0.0;
          float amp = 0.5;
          for (int i = 0; i < 4; i++) {
            v += amp * noise(p);
            p = p * 2.02 + vec2(17.1, 31.7);
            amp *= 0.5;
          }
          return v;
        }

        void main() {
          vec2 p = vUv - vec2(0.5);
          float r = length(p) * 2.0;
          if (r >= 1.0) discard;

          // Smooth bell falloff that reaches exact 0 well before the quad boundary
          float mask = pow(1.0 - r, 3.0) * (1.0 - smoothstep(0.25, 1.0, r));
          float cloud = fbm(p * 3.2 + vec2(uSeed, uSeed * 1.73));
          float wisp = smoothstep(0.24, 0.86, cloud);

          vec3 col = mix(uColorA, uColorB, cloud);
          float alpha = mask * wisp * uOpacity;
          gl_FragColor = vec4(col, alpha);
        }
      `,
    });
  }

  const NEBULA_PALETTES = [
    [0x0f3b4d, 0x1d687d], // deep space cyan-teal (matching space.jpg mood)
    [0x0d2b4c, 0x1e4e7a], // cosmic midnight blue
    [0x2b2242, 0x19475c], // subtle twilight nebula
    [0x4d2d18, 0x1a4254], // faint warm amber-teal dust echo
  ];

  const NEBULA_COUNT = window.innerWidth < 768 ? 10 : 16;
  const NEBULA_DEPTH = 1750;
  const nebulaMeshes = [];

  function resetNebula(mesh, randomZ) {
    const angle = Math.random() * Math.PI * 2;
    const radius = 160 + Math.random() * 540;
    mesh.position.set(
      Math.cos(angle) * radius * 1.35,
      Math.sin(angle) * radius * 0.9,
      randomZ ? -Math.random() * NEBULA_DEPTH - 220 : -NEBULA_DEPTH - Math.random() * 240
    );
    const scaleX = 520 + Math.random() * 520;
    const scaleY = scaleX * (0.65 + Math.random() * 0.5);
    mesh.scale.set(scaleX, scaleY, 1);
    mesh.rotation.z = Math.random() * Math.PI * 2;
    mesh.userData.baseOpacity = 0.22 + Math.random() * 0.16;
    mesh.userData.speed = 0.55 + Math.random() * 0.4;
    mesh.userData.rotSpeed = (Math.random() - 0.5) * 0.03;
  }

  for (let i = 0; i < NEBULA_COUNT; i++) {
    const [cA, cB] = NEBULA_PALETTES[i % NEBULA_PALETTES.length];
    const mat = createNebulaMaterial(cA, cB, 3.7 + i * 11.3);
    const mesh = new THREE.Mesh(nebulaPlaneGeo, mat);
    resetNebula(mesh, true);
    scene.add(mesh);
    nebulaMeshes.push(mesh);
  }

  // ---------------------------------------------------------------------------
  // Resize & Visibility Handling
  // ---------------------------------------------------------------------------
  function handleResize() {
    const w = window.innerWidth;
    const h = window.innerHeight;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);

    camera.aspect = w / h;
    camera.updateProjectionMatrix();

    renderer.setPixelRatio(dpr);
    renderer.setSize(w, h, false);

    farMat.uniforms.uPixelRatio.value = dpr;
    headMat.uniforms.uPixelRatio.value = dpr;

    // Re-render current frozen frame without advancing animation when paused
    if (isPaused) {
      renderer.render(scene, camera);
    }
  }

  window.addEventListener('resize', handleResize);

  // Calm cruise speeds (units per second)
  const FAR_BASE_SPEED = isSubtle ? 22 : 45;
  const STREAK_BASE_SPEED = isSubtle ? 75 : 155;
  const NEBULA_BASE_SPEED = isSubtle ? 26 : 55;

  const STORAGE_KEY = 'space-bg-paused';
  let savedPaused = null;
  try {
    savedPaused = window.localStorage.getItem(STORAGE_KEY);
  } catch (_) {}

  let isPaused = savedPaused !== null ? savedPaused === 'true' : prefersReducedMotion;
  let lastTime = performance.now();
  let elapsed = 0;
  let animId = null;

  function updateScene(dt) {
    elapsed += dt;
    farMat.uniforms.uTime.value = elapsed;

    // 1. Advance far stars
    const farAttr = farGeo.attributes.position;
    for (let i = 0; i < FAR_COUNT; i++) {
      const idx = i * 3 + 2;
      farPositions[idx] += FAR_BASE_SPEED * dt;
      if (farPositions[idx] > 15) {
        resetFarStar(i, false);
      }
    }
    farAttr.needsUpdate = true;

    // 2. Advance streaming particles
    for (let i = 0; i < STREAK_COUNT; i++) {
      streakZ[i] += STREAK_BASE_SPEED * streakSpeeds[i] * dt;
      if (streakZ[i] > 45) {
        resetStreak(i, false);
      }
    }
    syncStreakBuffers();
    lineGeo.attributes.position.needsUpdate = true;
    headGeo.attributes.position.needsUpdate = true;

    // 3. Advance subtle FBM nebula clouds
    for (let i = 0; i < NEBULA_COUNT; i++) {
      const mesh = nebulaMeshes[i];
      mesh.position.z += NEBULA_BASE_SPEED * mesh.userData.speed * dt;
      mesh.rotation.z += mesh.userData.rotSpeed * dt;
      if (mesh.position.z > 80) {
        resetNebula(mesh, false);
      }

      const dist = -mesh.position.z;
      const farFade = 1.0 - THREE.MathUtils.smoothstep(dist, NEBULA_DEPTH * 0.45, NEBULA_DEPTH);
      const nearFade = THREE.MathUtils.smoothstep(dist, 120, 480);
      mesh.material.uniforms.uOpacity.value = mesh.userData.baseOpacity * farFade * nearFade;
    }

    // 4. Gentle organic camera cruise (no pointer tracking)
    camera.position.x = Math.sin(elapsed * 0.14) * 5;
    camera.position.y = Math.cos(elapsed * 0.11) * 4;
    camera.lookAt(0, 0, -600);
    camera.rotateZ(Math.sin(elapsed * 0.08) * 0.022);
  }

  function startLoop() {
    if (animId !== null || isPaused || document.hidden) return;
    lastTime = performance.now();
    animId = requestAnimationFrame(renderFrame);
  }

  function stopLoop() {
    if (animId !== null) {
      cancelAnimationFrame(animId);
      animId = null;
    }
  }

  function renderFrame(now) {
    if (isPaused) {
      animId = null;
      return;
    }
    animId = requestAnimationFrame(renderFrame);
    const dt = Math.min((now - lastTime) / 1000, 0.05);
    lastTime = now;

    updateScene(dt);
    renderer.render(scene, camera);
  }

  document.addEventListener('visibilitychange', () => {
    if (document.hidden) {
      stopLoop();
    } else if (!isPaused) {
      startLoop();
    }
  });

  // Floating pause/resume button (freezes WebGL scene exactly at current frame)
  const PAUSE_ICON =
    '<svg viewBox="0 0 24 24" width="15" height="15" fill="currentColor" aria-hidden="true">' +
    '<rect x="6" y="5" width="4" height="14" rx="1.2"></rect>' +
    '<rect x="14" y="5" width="4" height="14" rx="1.2"></rect>' +
    '</svg>';
  const PLAY_ICON =
    '<svg viewBox="0 0 24 24" width="15" height="15" fill="currentColor" aria-hidden="true">' +
    '<path d="M8 5.4v13.2a1 1 0 0 0 1.52.85l10.2-6.6a1 1 0 0 0 0-1.7L9.52 4.55A1 1 0 0 0 8 5.4z"></path>' +
    '</svg>';

  const toggleBtn = document.createElement('button');
  toggleBtn.type = 'button';
  toggleBtn.className = 'space-motion-toggle';

  function syncToggleUI() {
    toggleBtn.classList.toggle('is-paused', isPaused);
    toggleBtn.setAttribute('aria-pressed', String(isPaused));
    const label = isPaused ? '恢复动态背景' : '暂停动态背景';
    toggleBtn.setAttribute('aria-label', label);
    toggleBtn.setAttribute('title', label);
    toggleBtn.innerHTML = isPaused ? PLAY_ICON : PAUSE_ICON;
  }

  toggleBtn.addEventListener('click', () => {
    isPaused = !isPaused;
    try {
      window.localStorage.setItem(STORAGE_KEY, String(isPaused));
    } catch (_) {}
    if (isPaused) {
      stopLoop();
    } else {
      startLoop();
    }
    syncToggleUI();
  });

  syncToggleUI();
  document.body.appendChild(toggleBtn);

  // Render initial frame and reveal canvas smoothly
  updateScene(0.016);
  renderer.render(scene, camera);
  document.documentElement.classList.add('space-webgl-ready');

  if (!isPaused) {
    startLoop();
  }
})();
