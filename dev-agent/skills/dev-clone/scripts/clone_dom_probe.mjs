/**
 * Shared Playwright DOM, Design-Token, Motion, and Shared-Visual-State probes
 * reused by both clone_extract.mjs and clone_verify.mjs.
 */

export const VIEWPORTS = {
  desktop: { width: 1440, height: 900 },
  tablet: { width: 768, height: 1024 },
  mobile: { width: 390, height: 844 },
};

/**
 * Scroll smoothly from top to bottom so lazy-loaded images, videos, and fonts hydrate.
 */
export async function hydrateByScrolling(page, stepPx = 450, pauseMs = 120) {
  await page.evaluate(
    async ({ step, pause }) => {
      const total = Math.max(
        document.body ? document.body.scrollHeight : 0,
        document.documentElement ? document.documentElement.scrollHeight : 0
      );
      for (let y = 0; y <= total; y += step) {
        window.scrollTo(0, y);
        await new Promise((r) => setTimeout(r, pause));
      }
      window.scrollTo(0, 0);
      if (document.fonts && document.fonts.ready) {
        await document.fonts.ready;
      }
    },
    { step: stepPx, pause: pauseMs }
  );
  await page.waitForTimeout(350);
}

/**
 * Scroll to percentage offsets (e.g. [0, 25, 50, 75, 100]) and run callback per step.
 */
export async function visitScrollSteps(page, steps, onStep) {
  const maxScroll = await page.evaluate(() => {
    const h = Math.max(
      document.body ? document.body.scrollHeight : 0,
      document.documentElement ? document.documentElement.scrollHeight : 0
    );
    return Math.max(0, h - window.innerHeight);
  });

  for (const pct of steps) {
    const targetY = Math.round((maxScroll * pct) / 100);
    await page.evaluate((y) => window.scrollTo({ top: y, behavior: 'instant' }), targetY);
    await page.waitForTimeout(350);
    await onStep(pct, targetY);
  }
  await page.evaluate(() => window.scrollTo({ top: 0, behavior: 'instant' }));
  await page.waitForTimeout(200);
}

/**
 * Extract computed design tokens, CSS custom properties, typography hierarchy,
 * and @font-face declarations from the live DOM.
 */
export async function extractDesignTokens(page) {
  return page.evaluate(() => {
    const cssVars = {};
    const fontFaces = [];

    for (const sheet of Array.from(document.styleSheets || [])) {
      let rules;
      try {
        rules = sheet.cssRules;
      } catch {
        continue; // Cross-origin stylesheet without CORS headers
      }
      if (!rules) continue;
      for (const rule of Array.from(rules)) {
        if (rule.type === CSSRule.STYLE_RULE && rule.selectorText === ':root') {
          for (const prop of Array.from(rule.style)) {
            if (prop.startsWith('--')) {
              cssVars[prop] = rule.style.getPropertyValue(prop).trim();
            }
          }
        } else if (rule.type === CSSRule.FONT_FACE_RULE) {
          fontFaces.push({
            fontFamily: rule.style.getPropertyValue('font-family').replace(/['"]/g, '').trim(),
            fontWeight: rule.style.getPropertyValue('font-weight').trim() || '400',
            fontStyle: rule.style.getPropertyValue('font-style').trim() || 'normal',
            fontDisplay: rule.style.getPropertyValue('font-display').trim() || 'auto',
            src: rule.style.getPropertyValue('src').trim(),
            unicodeRange: rule.style.getPropertyValue('unicode-range').trim() || null,
          });
        }
      }
    }

    const loadedFonts = [];
    if (document.fonts) {
      for (const f of document.fonts) {
        loadedFonts.push({
          family: f.family.replace(/['"]/g, '').trim(),
          weight: f.weight,
          style: f.style,
          status: f.status,
        });
      }
    }

    const colorFreq = { backgrounds: {}, text: {}, borders: {} };
    const radiiSet = new Set();
    const shadowSet = new Set();

    const bump = (map, val) => {
      if (!val || val === 'rgba(0, 0, 0, 0)' || val === 'transparent') return;
      map[val] = (map[val] || 0) + 1;
    };

    const allEls = Array.from(document.querySelectorAll('body, header, nav, main, section, footer, h1, h2, h3, h4, p, a, button, input, div')).slice(0, 800);
    for (const el of allEls) {
      const cs = window.getComputedStyle(el);
      if (cs.display === 'none' || cs.visibility === 'hidden') continue;
      bump(colorFreq.backgrounds, cs.backgroundColor);
      bump(colorFreq.text, cs.color);
      if (cs.borderTopWidth !== '0px') bump(colorFreq.borders, cs.borderTopColor);
      if (cs.borderRadius && cs.borderRadius !== '0px') radiiSet.add(cs.borderRadius);
      if (cs.boxShadow && cs.boxShadow !== 'none') shadowSet.add(cs.boxShadow);
    }

    const sortTop = (map, limit = 12) =>
      Object.entries(map)
        .sort((a, b) => b[1] - a[1])
        .slice(0, limit)
        .map(([value, count]) => ({ value, count }));

    const sampleType = (selector) => {
      const el = document.querySelector(selector);
      if (!el) return null;
      const cs = window.getComputedStyle(el);
      return {
        fontFamily: cs.fontFamily,
        fontSize: cs.fontSize,
        fontWeight: cs.fontWeight,
        lineHeight: cs.lineHeight,
        letterSpacing: cs.letterSpacing,
        color: cs.color,
      };
    };

    const bodyStyle = sampleType('body');
    const typography = {
      body: bodyStyle,
      h1: sampleType('h1'),
      h2: sampleType('h2'),
      h3: sampleType('h3'),
      h4: sampleType('h4'),
      button: sampleType('button, [role="button"]'),
      link: sampleType('a'),
    };

    return {
      title: document.title || '',
      cssVariables: cssVars,
      fontFaces,
      loadedFonts,
      palette: {
        backgrounds: sortTop(colorFreq.backgrounds),
        text: sortTop(colorFreq.text),
        borders: sortTop(colorFreq.borders),
      },
      typography,
      radii: Array.from(radiiSet).slice(0, 16),
      shadows: Array.from(shadowSet).slice(0, 12),
    };
  });
}

/**
 * Capture canonical Shared Visual State (Shared VS) for deterministic geometry,
 * typography, asset health, and overflow verification.
 */
export async function captureSharedVisualState(page, label = 'desktop') {
  return page.evaluate((vpLabel) => {
    const imgs = Array.from(document.querySelectorAll('img'));
    const brokenImages = imgs
      .filter((img) => {
        const cs = window.getComputedStyle(img);
        return cs.display !== 'none' && cs.visibility !== 'hidden' && (!img.complete || img.naturalWidth === 0);
      })
      .map((img) => ({ src: img.getAttribute('src') || '', alt: img.getAttribute('alt') || '' }));

    const videos = Array.from(document.querySelectorAll('video')).map((v) => ({
      src: v.currentSrc || v.getAttribute('src') || '',
      poster: v.getAttribute('poster') || '',
      readyState: v.readyState,
    }));

    const fontStatuses = document.fonts
      ? Array.from(document.fonts).map((f) => ({ family: f.family, weight: f.weight, status: f.status }))
      : [];

    const nodes = [];
    const candidates = document.querySelectorAll('header, nav, main, section, footer, h1, h2, h3, p, a, button, img, video, svg');
    let idx = 0;
    for (const el of candidates) {
      if (idx >= 250) break;
      const rect = el.getBoundingClientRect();
      if (rect.width < 2 || rect.height < 2) continue;
      const cs = window.getComputedStyle(el);
      if (cs.display === 'none' || cs.visibility === 'hidden' || cs.opacity === '0') continue;

      const tag = el.tagName.toLowerCase();
      const idPart = el.id ? `#${el.id}` : '';
      const clsPart =
        typeof el.className === 'string' && el.className.trim()
          ? '.' + el.className.trim().split(/\s+/).slice(0, 2).join('.')
          : '';
      const text = (el.innerText || el.getAttribute('alt') || '').replace(/\s+/g, ' ').trim().slice(0, 80);

      nodes.push({
        key: `${tag}${idPart}${clsPart}`,
        tag,
        text,
        rect: {
          x: Math.round(rect.left + window.scrollX),
          y: Math.round(rect.top + window.scrollY),
          w: Math.round(rect.width),
          h: Math.round(rect.height),
        },
        style: {
          fontFamily: cs.fontFamily,
          fontSize: cs.fontSize,
          fontWeight: cs.fontWeight,
          lineHeight: cs.lineHeight,
          color: cs.color,
          backgroundColor: cs.backgroundColor,
          opacity: cs.opacity,
          transform: cs.transform,
        },
      });
      idx += 1;
    }

    return {
      label: vpLabel,
      innerWidth: window.innerWidth,
      innerHeight: window.innerHeight,
      scrollWidth: document.documentElement.scrollWidth,
      scrollHeight: document.documentElement.scrollHeight,
      overflowX: document.documentElement.scrollWidth > window.innerWidth + 1,
      brokenImages,
      videos,
      fontStatuses,
      nodeCount: nodes.length,
      nodes,
    };
  }, label);
}

/**
 * Extract native Web Animations API (WAAPI) animations and exposed GSAP/ScrollTrigger state.
 */
export async function extractRuntimeAnimations(page) {
  return page.evaluate(() => {
    const waapi = document.getAnimations().map((anim) => {
      const eff = anim.effect;
      let targetDesc = null;
      let keyframes = null;
      let timing = null;
      if (eff && eff.target) {
        const t = eff.target;
        targetDesc = `${t.tagName.toLowerCase()}${t.id ? '#' + t.id : ''}`;
      }
      if (eff && typeof eff.getKeyframes === 'function') {
        try {
          keyframes = eff.getKeyframes().slice(0, 12);
        } catch {
          keyframes = null;
        }
      }
      if (eff && typeof eff.getTiming === 'function') {
        try {
          timing = eff.getTiming();
        } catch {
          timing = null;
        }
      }
      return {
        type: anim.constructor ? anim.constructor.name : 'Animation',
        animationName: anim.animationName || null,
        id: anim.id || null,
        playState: anim.playState,
        target: targetDesc,
        timing,
        keyframes,
      };
    });

    const gsapInfo = {
      present: Boolean(window.gsap),
      version: window.gsap ? window.gsap.version : null,
      scrollTriggerPresent: Boolean(window.ScrollTrigger),
      scrollTriggers: [],
    };

    if (window.ScrollTrigger && typeof window.ScrollTrigger.getAll === 'function') {
      try {
        gsapInfo.scrollTriggers = window.ScrollTrigger.getAll().map((st) => ({
          start: st.start,
          end: st.end,
          scrub: st.vars ? st.vars.scrub ?? null : null,
          pin: Boolean(st.pin),
          trigger: st.trigger
            ? `${st.trigger.tagName.toLowerCase()}${st.trigger.id ? '#' + st.trigger.id : ''}`
            : null,
          markers: Boolean(st.vars && st.vars.markers),
        }));
      } catch {
        gsapInfo.scrollTriggers = [];
      }
    }

    const lenisPresent = Boolean(window.Lenis || document.documentElement.classList.contains('lenis'));

    return {
      waapiCount: waapi.length,
      waapi: waapi.slice(0, 100),
      gsap: gsapInfo,
      lenisPresent,
    };
  });
}

/**
 * Snapshot visible elements' transforms & opacities at the current scroll offset
 * to infer scroll-linked motion even when GSAP is closure-scoped.
 */
export async function captureScrollMotionSnapshot(page) {
  return page.evaluate(() => {
    const els = Array.from(document.querySelectorAll('section, header, main > *, [data-scroll], [style*="transform"], [style*="opacity"], h1, h2, img, video'));
    const out = [];
    for (const el of els.slice(0, 120)) {
      const cs = window.getComputedStyle(el);
      const rect = el.getBoundingClientRect();
      if (rect.width < 4 || rect.height < 4) continue;
      if (cs.transform === 'none' && cs.opacity === '1') continue;
      out.push({
        tag: el.tagName.toLowerCase(),
        id: el.id || null,
        text: (el.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 40),
        opacity: cs.opacity,
        transform: cs.transform,
        top: Math.round(rect.top),
        left: Math.round(rect.left),
      });
    }
    return out;
  });
}
