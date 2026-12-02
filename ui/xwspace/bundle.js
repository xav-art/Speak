/* XWSpace helpers: window.XWSpace. Plain JavaScript, no build step, no dependencies.
   GSAP 3.13 is optional: heroEntrance needs gsap and SplitText; staggeredMenu uses gsap when present.
   Ideas from React Bits (Galaxy, Particles, Split Text, Count Up, Staggered Menu), rewritten for this system. */
(function () {
  'use strict';

  var root = document.documentElement;
  function cssVar(name) { return getComputedStyle(root).getPropertyValue(name).trim(); }
  function ms(name, fallback) { var v = parseFloat(cssVar(name)); return isNaN(v) ? fallback : v; }
  function reduced() { return window.matchMedia('(prefers-reduced-motion: reduce)').matches; }
  function noop() {}
  function motionPaused() { return root.getAttribute('data-xw-motion') === 'paused'; }

  /* Printing: numbers jump to their final value, and collapsed data tables open until the print ends. */
  var printing = false, printOpened = [];
  window.addEventListener('beforeprint', function () {
    printing = true;
    Array.prototype.forEach.call(document.querySelectorAll('.xw-report details:not([open])'), function (d) { d.open = true; printOpened.push(d); });
  });
  window.addEventListener('afterprint', function () {
    printing = false;
    printOpened.forEach(function (d) { d.open = false; });
    printOpened = [];
  });

  /* starfield: draws a quiet field of stars on a canvas in three depth layers.
     The field follows the pointer by 12px at most. It does not move on its own.
     With reduced motion, it stays still. */
  function starfield(canvas, opts) {
    opts = opts || {};
    var density = opts.density || 0.00012;
    var parallax = Math.min(12, opts.parallax == null ? 12 : opts.parallax);
    var host = opts.pointerTarget || canvas.parentElement;
    var color = opts.color || cssVar('--canvas-muted') || '#9aafb3';
    var ctx = canvas.getContext('2d');
    var stars = [];
    var w = 0, h = 0, dpr = 1, px = 0, py = 0, tx = 0, ty = 0, raf = 0, seed = 0;

    function rand() { seed = (seed * 16807) % 2147483647; return (seed - 1) / 2147483646; }
    function build() {
      var r = canvas.getBoundingClientRect();
      dpr = Math.min(window.devicePixelRatio || 1, 2);
      w = r.width; h = r.height;
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
      seed = opts.seed || 7;
      stars = [];
      var n = Math.round(w * h * density);
      for (var i = 0; i < n; i++) {
        var k = rand();
        var depth = k < 0.6 ? 0.3 : (k < 0.9 ? 0.6 : 1);
        stars.push({ x: rand() * w, y: rand() * h, r: 0.5 + depth * 0.9, a: 0.3 + depth * 0.6, d: depth });
      }
      draw();
    }
    function draw() {
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, w, h);
      ctx.fillStyle = color;
      for (var i = 0; i < stars.length; i++) {
        var s = stars[i];
        ctx.globalAlpha = s.a;
        ctx.beginPath();
        ctx.arc(s.x + px * s.d, s.y + py * s.d, s.r, 0, 6.2832);
        ctx.fill();
      }
      ctx.globalAlpha = 1;
    }
    function tick() {
      px += (tx - px) * 0.08;
      py += (ty - py) * 0.08;
      draw();
      raf = (Math.abs(tx - px) > 0.05 || Math.abs(ty - py) > 0.05) ? requestAnimationFrame(tick) : 0;
    }
    function onMove(e) {
      if (reduced()) return;
      var r = host.getBoundingClientRect();
      tx = -((e.clientX - r.left) / r.width - 0.5) * 2 * parallax;
      ty = -((e.clientY - r.top) / r.height - 0.5) * 2 * parallax;
      if (!raf) raf = requestAnimationFrame(tick);
    }
    var ro = typeof ResizeObserver === 'function' ? new ResizeObserver(build) : null;
    if (ro) ro.observe(canvas);
    host.addEventListener('pointermove', onMove);
    build();
    return {
      redraw: build,
      destroy: function () {
        if (ro) ro.disconnect();
        host.removeEventListener('pointermove', onMove);
        cancelAnimationFrame(raf);
      }
    };
  }

  /* countUp: moves a number to a new value in --xw-dur-slow, so a changed value reads as a change.
     Use it when a value changes, not on page load. The one exception is reportEntrance, which counts
     the ReportHeader numbers once as part of the entrance. With reduced motion, the value changes at once.
     Do not put it inside an aria-live region: a screen reader would read every frame. */
  function countUp(el, to, opts) {
    opts = opts || {};
    var decimals = opts.decimals != null ? opts.decimals : (String(to).split('.')[1] || '').length;
    var suffix = opts.unit ? ' ' + opts.unit : '';
    var fmt = new Intl.NumberFormat(opts.locale || 'en-GB', { minimumFractionDigits: decimals, maximumFractionDigits: decimals });
    var from = opts.from != null ? opts.from : parseFloat(el.getAttribute('data-value') || '0');
    el.setAttribute('data-value', String(to));
    var run = el.xwCountRun = (el.xwCountRun || 0) + 1;
    if (reduced() || printing || from === to) { el.textContent = fmt.format(to) + suffix; return; }
    var dur = opts.duration || ms('--xw-dur-slow', 400);
    var t0 = performance.now();
    function step(now) {
      if (run !== el.xwCountRun) return;
      if (printing) { el.textContent = fmt.format(to) + suffix; return; }
      var k = Math.max(0, Math.min(1, (now - t0) / dur));
      var eased = 1 - Math.pow(1 - k, 3);
      el.textContent = fmt.format(from + (to - from) * eased) + suffix;
      if (k < 1) requestAnimationFrame(step);
    }
    requestAnimationFrame(step);
  }

  /* panel: opens and closes a DetailPanel with the Web Animations API.
     Open: fade in and move up 8px in --xw-dur-base. Close: reverse in --xw-dur-exit, then hide.
     Focus moves to the close button on open and back to the opener on close. Escape closes. */
  function panel(el, opts) {
    opts = opts || {};
    var closeBtn = el.querySelector('[data-close]');
    var opener = null;
    function frames(entering) {
      var moved = reduced() ? 'none' : 'translateY(8px)';
      var a = [{ opacity: 0, transform: moved }, { opacity: 1, transform: 'none' }];
      return entering ? a : a.reverse();
    }
    function open(from) {
      opener = from || document.activeElement;
      el.hidden = false;
      el.animate(frames(true), { duration: ms('--xw-dur-base', 240), easing: cssVar('--xw-ease-out') || 'ease-out' });
      if (opts.onOpen) opts.onOpen();
      if (closeBtn) closeBtn.focus();
    }
    function close() {
      if (el.hidden) return Promise.resolve();
      var anim = el.animate(frames(false), { duration: ms('--xw-dur-exit', 170), easing: cssVar('--xw-ease-in') || 'ease-in' });
      return anim.finished.then(function () {
        el.hidden = true;
        if (opts.onClose) opts.onClose();
        if (opener && opener.focus) opener.focus();
      });
    }
    function onKey(e) { if (e.key === 'Escape' && !el.hidden) close(); }
    if (closeBtn) closeBtn.addEventListener('click', close);
    document.addEventListener('keydown', onKey);
    return {
      open: open,
      close: close,
      destroy: function () {
        document.removeEventListener('keydown', onKey);
        if (closeBtn) closeBtn.removeEventListener('click', close);
      }
    };
  }

  /* explorer: pan, drill-in and breadcrumb for an ExplorerStage.
     Expects .xw-explorer__field, .xw-node buttons with data-name and data-meta, .xw-crumbs,
     .xw-readout and optional [data-zoom="in"] and [data-zoom="out"] buttons. */
  function explorer(stage, opts) {
    opts = opts || {};
    var field = stage.querySelector('.xw-explorer__field');
    var crumbs = stage.querySelector('.xw-crumbs');
    var readout = stage.querySelector('.xw-readout');
    var nodes = Array.prototype.slice.call(stage.querySelectorAll('.xw-node'));
    var rootLabel = opts.rootLabel || stage.getAttribute('data-root') || 'Overview';
    var depth = opts.zoom || 2.4;
    var s = { z: 1, fx: 0, fy: 0, px: 0, py: 0 };

    function render() {
      field.style.transform = 'translate(' + (s.px - s.fx) + 'px,' + (s.py - s.fy) + 'px) scale(' + s.z + ')';
    }
    function crumb(text, current) {
      var li = document.createElement('li');
      if (current) { li.setAttribute('aria-current', 'location'); li.textContent = text; return li; }
      var b = document.createElement('button');
      b.type = 'button';
      b.textContent = text;
      b.addEventListener('click', reset);
      li.appendChild(b);
      return li;
    }
    function setCrumbs(name) {
      if (!crumbs) return;
      crumbs.textContent = '';
      if (!name) { crumbs.appendChild(crumb(rootLabel, true)); return; }
      crumbs.appendChild(crumb(rootLabel, false));
      var sep = document.createElement('li');
      sep.setAttribute('aria-hidden', 'true');
      sep.textContent = '/';
      crumbs.appendChild(sep);
      crumbs.appendChild(crumb(name, true));
    }
    function say(text) { if (readout) readout.textContent = text; }
    function select(node) {
      nodes.forEach(function (n) { n.setAttribute('aria-pressed', String(n === node)); });
      var dx = node.offsetLeft - field.offsetWidth / 2;
      var dy = node.offsetTop - field.offsetHeight / 2;
      s.z = depth; s.fx = dx * depth; s.fy = dy * depth;
      render();
      setCrumbs(node.getAttribute('data-name'));
      say(node.getAttribute('data-name') + ': ' + node.getAttribute('data-meta'));
      if (opts.onSelect) opts.onSelect(node);
    }
    function reset() {
      nodes.forEach(function (n) { n.setAttribute('aria-pressed', 'false'); });
      s.z = 1; s.fx = 0; s.fy = 0;
      render();
      setCrumbs(null);
      say('The map shows ' + nodes.length + ' bodies. Select a body to zoom in.');
      if (opts.onReset) opts.onReset();
    }
    function zoomBy(f) {
      var nz = Math.min(4, Math.max(1, s.z * f));
      if (nz === 1) { reset(); return; }
      s.fx = s.fx / s.z * nz; s.fy = s.fy / s.z * nz; s.z = nz;
      render();
    }
    function onMove(e) {
      if (reduced()) return;
      var r = stage.getBoundingClientRect();
      s.px = -((e.clientX - r.left) / r.width - 0.5) * 24;
      s.py = -((e.clientY - r.top) / r.height - 0.5) * 24;
      render();
    }
    var handlers = [];
    function on(el, type, fn) { if (!el) return; el.addEventListener(type, fn); handlers.push([el, type, fn]); }
    nodes.forEach(function (n) { on(n, 'click', function () { select(n); }); });
    on(stage.querySelector('[data-zoom="in"]'), 'click', function () { zoomBy(1.4); });
    on(stage.querySelector('[data-zoom="out"]'), 'click', function () { zoomBy(1 / 1.4); });
    on(stage, 'pointermove', onMove);
    reset();
    return {
      select: select,
      reset: reset,
      destroy: function () { handlers.forEach(function (h) { h[0].removeEventListener(h[1], h[2]); }); }
    };
  }

  /* heroEntrance: the one expressive moment on a page. Needs gsap and SplitText 3.13 on the page.
     play() builds the timeline when called, so the page shows a complete hero until then.
     The title words rise out of a mask, then the lead and actions fade in. Under 0.8 s in total. */
  function heroEntrance(hero) {
    var g = window.gsap;
    var Split = window.SplitText;
    if (!g || !Split) return { play: noop, revert: noop };
    g.registerPlugin(Split);
    var q = g.utils.selector(hero);
    var mm = null;
    function revert() { if (mm) { mm.revert(); mm = null; } }
    function play() {
      revert();
      mm = g.matchMedia();
      mm.add({ motionOk: '(prefers-reduced-motion: no-preference)', reduce: '(prefers-reduced-motion: reduce)' }, function (ctx) {
        var reduce = ctx.conditions.reduce;
        var tl = g.timeline({ defaults: { ease: 'power2.out' } });
        if (reduce) {
          tl.from(q('.xw-hero__body'), { opacity: 0, duration: 0.2 });
          return;
        }
        var split = Split.create(q('.xw-hero__title')[0], { type: 'words', mask: 'words' });
        tl.from(q('.xw-hero__media'), { opacity: 0, scale: 1.04, duration: 0.5 })
          .from(split.words, { yPercent: 100, duration: 0.4, stagger: 0.04 }, '-=0.3')
          .from(q('.xw-hero__lead, .xw-hero__actions'), { opacity: 0, y: 12, duration: 0.3, stagger: 0.04 }, '-=0.2');
        return function () { split.revert(); };
      });
    }
    return { play: play, revert: revert };
  }

  /* staggeredMenu: opens a NavMenu as one sequence: the panel slides in 16px, then the links follow 30 ms apart.
     Uses gsap when present, else the Web Animations API. Keeps focus in the menu while open. */
  function staggeredMenu(nav, opts) {
    opts = opts || {};
    var opener = opts.opener || null;
    var scrim = opts.scrim || null;
    var links = Array.prototype.slice.call(nav.querySelectorAll('.xw-nav__primary a, .xw-nav__secondary a'));
    var closeBtn = nav.querySelector('[data-close]');
    function focusables() { return nav.querySelectorAll('a[href], button:not([disabled])'); }
    function setOpen(isOpen) {
      nav.hidden = !isOpen;
      if (scrim) scrim.hidden = !isOpen;
      if (opener) opener.setAttribute('aria-expanded', String(isOpen));
      root.classList.toggle('xw-menu-open', isOpen); // stops the page behind the menu from scrolling
    }
    function open() {
      setOpen(true);
      var reduce = reduced();
      var g = window.gsap;
      if (g) {
        var tl = g.timeline({ defaults: { ease: 'power2.out' } });
        tl.fromTo(nav, { opacity: 0, x: reduce ? 0 : -16 }, { opacity: 1, x: 0, duration: 0.24 });
        if (scrim) tl.fromTo(scrim, { opacity: 0 }, { opacity: 1, duration: 0.24 }, 0);
        if (!reduce) tl.fromTo(links, { opacity: 0, x: -12 }, { opacity: 1, x: 0, duration: 0.24, stagger: 0.03 }, '-=0.12');
        tl.set([nav].concat(links), { clearProps: 'opacity,transform' });
      } else {
        nav.animate([{ opacity: 0, transform: reduce ? 'none' : 'translateX(-16px)' }, { opacity: 1, transform: 'none' }],
          { duration: ms('--xw-dur-base', 240), easing: cssVar('--xw-ease-out') || 'ease-out' });
      }
      if (closeBtn) closeBtn.focus();
    }
    function close() {
      if (nav.hidden) return Promise.resolve();
      var reduce = reduced();
      var anim = nav.animate([{ opacity: 1, transform: 'none' }, { opacity: 0, transform: reduce ? 'none' : 'translateX(-16px)' }],
        { duration: ms('--xw-dur-exit', 170), easing: cssVar('--xw-ease-in') || 'ease-in' });
      if (scrim) scrim.animate([{ opacity: 1 }, { opacity: 0 }], { duration: ms('--xw-dur-exit', 170) });
      return anim.finished.then(function () {
        setOpen(false);
        if (opener) opener.focus();
      });
    }
    function onKey(e) {
      if (nav.hidden) return;
      if (e.key === 'Escape') { close(); return; }
      if (e.key !== 'Tab') return;
      var f = focusables();
      if (!f.length) return;
      var first = f[0], last = f[f.length - 1];
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
    }
    if (opener) opener.addEventListener('click', open);
    if (closeBtn) closeBtn.addEventListener('click', close);
    if (scrim) scrim.addEventListener('click', close);
    document.addEventListener('keydown', onKey);
    return {
      open: open,
      close: close,
      destroy: function () {
        document.removeEventListener('keydown', onKey);
        if (opener) opener.removeEventListener('click', open);
        if (closeBtn) closeBtn.removeEventListener('click', close);
        if (scrim) scrim.removeEventListener('click', close);
      }
    };
  }

  /* themeToggle: one button switches the page between the dark and the light theme.
     The page opens in the theme set on <html> (dark by default). Every colour cross-fades once in
     --xw-dur-base; with reduced motion the change is instant. The button label names the next theme.
     Print always uses the light theme, and the page returns to its theme after printing.
     opts.remember: true keeps the choice in localStorage. Default false, so each page opens dark. */
  function themeToggle(btn, opts) {
    opts = opts || {};
    var key = opts.storageKey || 'xw-theme';
    var timer = null;
    var printed = null;
    function current() { return root.getAttribute('data-theme') === 'light' ? 'light' : 'dark'; }
    function label() {
      var next = current() === 'dark' ? 'light' : 'dark';
      btn.setAttribute('aria-label', 'Switch to the ' + next + ' theme');
      btn.setAttribute('title', 'Switch to the ' + next + ' theme');
    }
    function apply(theme, animate) {
      if (animate && !reduced()) {
        root.classList.add('xw-theme-switching');
        clearTimeout(timer);
        timer = setTimeout(function () { root.classList.remove('xw-theme-switching'); }, ms('--xw-dur-base', 240) + 60);
      }
      root.setAttribute('data-theme', theme);
      label();
    }
    if (opts.remember) {
      try { var saved = localStorage.getItem(key); if (saved === 'light' || saved === 'dark') apply(saved, false); } catch (e) { /* storage blocked */ }
    }
    label();
    function onClick() {
      var next = current() === 'dark' ? 'light' : 'dark';
      apply(next, true);
      if (opts.remember) { try { localStorage.setItem(key, next); } catch (e) { /* storage blocked */ } }
      var icon = btn.querySelector(next === 'dark' ? '.xw-theme-toggle__moon' : '.xw-theme-toggle__sun');
      if (icon && !reduced()) {
        icon.animate([{ opacity: 0, transform: 'rotate(-45deg)' }, { opacity: 1, transform: 'none' }],
          { duration: ms('--xw-dur-base', 240), easing: cssVar('--xw-ease-out') || 'ease-out' });
      }
    }
    function beforePrint() { printed = current(); if (printed !== 'light') root.setAttribute('data-theme', 'light'); }
    function afterPrint() { if (printed) root.setAttribute('data-theme', printed); printed = null; }
    btn.addEventListener('click', onClick);
    window.addEventListener('beforeprint', beforePrint);
    window.addEventListener('afterprint', afterPrint);
    return {
      set: function (theme) { apply(theme === 'light' ? 'light' : 'dark', true); },
      destroy: function () {
        btn.removeEventListener('click', onClick);
        window.removeEventListener('beforeprint', beforePrint);
        window.removeEventListener('afterprint', afterPrint);
      }
    };
  }

  /* reportEntrance: the one expressive moment of a screen report, with the Web Animations API (no GSAP).
     The photo settles from 104% in 600 ms, the header text and the headline figure rise 12px, 40 ms apart,
     then the StatTiles in the figures row follow, 60 ms apart. Every [data-count] number in the header and
     in the figures row counts up once from 0. All of it ends within 1.2 s.
     The HTML holds the final values, so the page is complete without the script and with reduced motion. */
  function reportEntrance(header, opts) {
    opts = opts || {};
    var figures = opts.figures || document.querySelector('.xw-report-figures');
    function count(scope, delay) {
      Array.prototype.forEach.call(scope.querySelectorAll('[data-count]'), function (n) {
        var raw = n.getAttribute('data-count');
        var to = parseFloat(raw);
        if (isNaN(to)) return;
        var decimals = (String(raw).split('.')[1] || '').length;
        n.textContent = '0';
        setTimeout(function () { countUp(n, to, { from: 0, decimals: decimals, duration: 700 }); }, delay);
      });
    }
    function play() {
      if (reduced() || !header.animate) return;
      var ease = cssVar('--xw-ease-out') || 'ease-out';
      var rise = [{ opacity: 0, transform: 'translateY(12px)' }, { opacity: 1, transform: 'none' }];
      var media = header.querySelector('.xw-report-header__media');
      if (media) media.animate([{ opacity: 0, transform: 'scale(1.04)' }, { opacity: 1, transform: 'none' }], { duration: 600, easing: ease });
      Array.prototype.forEach.call(header.querySelectorAll('.xw-report-header__body > *'), function (el, i) {
        el.animate(rise, { duration: 320, delay: 120 + i * 40, easing: ease, fill: 'backwards' });
      });
      count(header, 280);
      if (figures) {
        Array.prototype.forEach.call(figures.querySelectorAll('.xw-stat'), function (el, i) {
          el.animate(rise, { duration: 320, delay: 360 + i * 60, easing: ease, fill: 'backwards' });
        });
        count(figures, 360);
      }
    }
    return { play: play };
  }

  /* meters: each DataTable meter fills once, from its earlier value to its new value, when its row first
     comes into view: 400 ms, transform only. It explains the change, so it is the one motion allowed in a
     report body. With reduced motion, or without IntersectionObserver, the meters stay still. */
  function meters(root) {
    root = root || document;
    if (reduced() || !('IntersectionObserver' in window) || !Element.prototype.animate) return { destroy: noop };
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (en) {
        if (!en.isIntersecting) return;
        io.unobserve(en.target);
        var fill = en.target.querySelector('.xw-meter__fill');
        var was = en.target.querySelector('.xw-meter__was');
        if (!fill) return;
        var now = parseFloat(fill.style.width) || 0;
        var from = was ? (parseFloat(was.style.left) || 0) : 0;
        if (now <= 0 || from >= now) return;
        fill.animate([{ transform: 'scaleX(' + (from / now) + ')' }, { transform: 'none' }],
          { duration: ms('--xw-dur-slow', 400), easing: cssVar('--xw-ease-in-out') || 'ease-in-out' });
      });
    }, { rootMargin: '0px 0px -10% 0px' });
    Array.prototype.forEach.call(root.querySelectorAll('.xw-meter'), function (m) { io.observe(m); });
    return { destroy: function () { io.disconnect(); } };
  }

  /* compactCharts: under 560px a Chart plot is too small to read. The CSS hides the plot, and this helper
     opens the data table of each Chart, so the numbers show instead. */
  function compactCharts(root) {
    root = root || document;
    var mq = window.matchMedia('(max-width: 560px)');
    var opened = [];
    function apply() {
      if (mq.matches) {
        Array.prototype.forEach.call(root.querySelectorAll('.xw-chart details'), function (d) {
          if (!d.open) { d.open = true; opened.push(d); }
        });
      } else {
        // Back on a wide screen: close only the tables this helper opened, not the ones the reader opened.
        opened.forEach(function (d) { d.open = false; });
        opened = [];
      }
    }
    apply();
    if (mq.addEventListener) mq.addEventListener('change', apply);
    return { destroy: function () { if (mq.removeEventListener) mq.removeEventListener('change', apply); } };
  }

  /* sectionNav: fills a SectionNav from the report sections and marks the section in view with
     aria-current, which moves the accent underline. If the list is empty, it builds one link for each
     <section id> in the report from its first heading, with the section number when there is one. A click scrolls smoothly, or jumps with reduced motion. */
  function sectionNav(nav, opts) {
    opts = opts || {};
    var scope = opts.root || document.querySelector('.xw-report') || document;
    var list = nav.querySelector('.xw-section-nav__links');
    if (list && !list.children.length) {
      Array.prototype.forEach.call(scope.querySelectorAll('section[id]'), function (s) {
        var h = s.querySelector('h2, h3');
        if (!h) return;
        var li = document.createElement('li');
        var a = document.createElement('a');
        a.href = '#' + s.id;
        var num = s.querySelector('.xw-report-section__num');
        if (num) {
          var n = document.createElement('span');
          n.className = 'xw-section-nav__num';
          n.textContent = num.textContent.trim();
          a.appendChild(n);
        }
        a.appendChild(document.createTextNode(h.getAttribute('data-nav') || h.textContent.trim()));
        li.appendChild(a);
        list.appendChild(li);
      });
    }
    var links = Array.prototype.slice.call(nav.querySelectorAll('.xw-section-nav__links a[href^="#"]'));
    var targets = links.map(function (a) { return document.getElementById(a.getAttribute('href').slice(1)); });
    function mark(id) { links.forEach(function (a) { a.setAttribute('aria-current', String(a.getAttribute('href') === '#' + id)); }); }
    function onClick(e) {
      var t = document.getElementById(this.getAttribute('href').slice(1));
      if (!t) return;
      e.preventDefault();
      t.scrollIntoView({ behavior: reduced() ? 'auto' : 'smooth', block: 'start' });
      history.replaceState(null, '', '#' + t.id);
    }
    links.forEach(function (a) { a.addEventListener('click', onClick); });
    if (targets[0]) mark(targets[0].id);
    var io = null;
    if ('IntersectionObserver' in window) {
      io = new IntersectionObserver(function (entries) {
        entries.forEach(function (en) { if (en.isIntersecting) mark(en.target.id); });
      }, { rootMargin: '-20% 0px -70% 0px' });
      targets.forEach(function (t) { if (t) io.observe(t); });
    }
    return {
      destroy: function () {
        if (io) io.disconnect();
        links.forEach(function (a) { a.removeEventListener('click', onClick); });
      }
    };
  }

  /* whenInView: runs fn once, when el first enters the view. It also runs before printing, at once with
     reduced motion, and at once without IntersectionObserver, so content never stays hidden.
     el carries data-xw-in-view="pending" or "done"; scripts/motion_check.mjs reads it. */
  function whenInView(el, fn, opts) {
    opts = opts || {};
    var done = false, io = null;
    el.setAttribute('data-xw-in-view', 'pending');
    function stop() { if (io) io.disconnect(); window.removeEventListener('beforeprint', run); }
    function run() {
      if (done) return;
      done = true;
      el.setAttribute('data-xw-in-view', 'done');
      stop();
      fn();
    }
    window.addEventListener('beforeprint', run);
    if (reduced() || !('IntersectionObserver' in window)) { run(); return { run: run, destroy: noop }; }
    io = new IntersectionObserver(function (entries) {
      if (entries.some(function (en) { return en.isIntersecting; })) run();
    }, { rootMargin: opts.rootMargin || '0px 0px -12% 0px' });
    io.observe(el);
    return { run: run, destroy: stop };
  }

  /* fadeSwap: fades el out in --xw-dur-exit, runs fn to change its content, and fades el back in.
     With reduced motion, fn runs at once. */
  function fadeSwap(el, fn) {
    if (reduced() || !el.animate) { fn(); return; }
    var out = el.animate([{ opacity: 1 }, { opacity: 0 }], { duration: ms('--xw-dur-exit', 170), easing: cssVar('--xw-ease-in') || 'ease-in', fill: 'forwards' });
    out.onfinish = function () {
      fn();
      out.cancel();
      el.animate([{ opacity: 0 }, { opacity: 1 }], { duration: ms('--xw-dur-base', 240), easing: cssVar('--xw-ease-out') || 'ease-out' });
    };
  }

  /* canvasLoop: the frame loop for a canvas motion graphic. It sizes the canvas for the screen, stops when
     the canvas is out of view or the tab is hidden, and draws one still, final frame with reduced motion.
     The entrance starts when the canvas is first in view, and time away from view does not count.
     draw(ctx, frame) gets w, h, t (seconds of motion), dt, and enter (0 to 1, eased over --xw-dur-entrance). */
  function canvasLoop(canvas, draw, opts) {
    opts = opts || {};
    var ctx = opts.context || canvas.getContext('2d'), is2d = !opts.context;
    var frame = { w: 0, h: 0, dpr: 1, t: 0, dt: 0, enter: 0 };
    var useIo = 'IntersectionObserver' in window, onScreen = !useIo;
    var raf = 0, last = 0, started = 0, awayAt = 0, paused = false, destroyed = false, entranceDone = false;
    var enterMs = opts.enter != null ? opts.enter : ms('--xw-dur-entrance', 1200);
    function paint() {
      if (destroyed || !ctx) return;
      if (is2d) { ctx.setTransform(frame.dpr, 0, 0, frame.dpr, 0, 0); ctx.clearRect(0, 0, frame.w, frame.h); }
      draw(ctx, frame);
    }
    function size() {
      if (destroyed) return;
      var r = canvas.getBoundingClientRect();
      frame.dpr = Math.min(window.devicePixelRatio || 1, 2);
      frame.w = r.width; frame.h = r.height;
      canvas.width = Math.round(r.width * frame.dpr);
      canvas.height = Math.round(r.height * frame.dpr);
      if (opts.onResize) opts.onResize(frame);
      paint();
    }
    function schedule() {
      if (raf || destroyed || !onScreen || document.hidden || motionPaused()) return;
      raf = requestAnimationFrame(tick);
    }
    function tick(now) {
      raf = 0;
      if (destroyed) return;
      if (!started) { started = now; last = now; }
      frame.dt = Math.max(0, Math.min(0.05, (now - last) / 1000));
      last = now;
      if (!paused && !motionPaused()) frame.t += frame.dt;
      var k = enterMs && !entranceDone ? Math.max(0, Math.min(1, (now - started) / enterMs)) : 1;
      if (k >= 1) entranceDone = true;
      frame.enter = 1 - Math.pow(1 - k, 3);
      paint();
      schedule();
    }
    function away() {
      cancelAnimationFrame(raf); raf = 0;
      if (!awayAt) awayAt = performance.now();
    }
    function back() {
      var now = performance.now();
      if (awayAt && started) started += now - awayAt;
      awayAt = 0; last = now;
      schedule();
    }
    function skipEntrance() { if (!started) { entranceDone = true; frame.enter = 1; paint(); } }
    function onState() {
      if (document.hidden || motionPaused()) { away(); if (motionPaused()) skipEntrance(); }
      else if (onScreen) back();
    }
    var still = reduced();
    if (still || motionPaused()) { frame.enter = 1; entranceDone = true; }
    var ro = typeof ResizeObserver === 'function' ? new ResizeObserver(size) : null;
    if (ro) ro.observe(canvas);
    size();
    var io = null;
    if (!still) {
      document.addEventListener('visibilitychange', onState);
      document.addEventListener('xw:motion', onState);
      if (useIo) {
        io = new IntersectionObserver(function (e) {
          onScreen = e[e.length - 1].isIntersecting;
          if (onScreen && !document.hidden && !motionPaused()) back(); else away();
        });
        io.observe(canvas);
      }
      schedule();
    }
    return {
      frame: frame,
      redraw: paint,
      pause: function (v) { paused = !!v; },
      destroy: function () {
        destroyed = true;
        cancelAnimationFrame(raf);
        if (ro) ro.disconnect();
        if (io) io.disconnect();
        document.removeEventListener('visibilitychange', onState);
        document.removeEventListener('xw:motion', onState);
      }
    };
  }

  /* dataOrbit: a banner where each moon is one item. Moon size shows the value, and the two-colour disc
     shows the share. The central body is picked at random from opts.images each time the page opens. */
  function dataOrbit(canvas, opts) {
    var host = opts.host || canvas.parentElement;
    var css = getComputedStyle(canvas);
    function token(n, fb) { return css.getPropertyValue(n).trim() || fb; }
    var col = { a: token('--data-1', '#3a9fd6'), b: token('--data-2', '#c8744a'), line: token('--canvas-line', '#3a4752'), text: token('--canvas-text', '#eef1ee'), body: token('--palette-slate', '#2e3944') };
    var fmt = new Intl.NumberFormat('en-GB');
    var unit = opts.unit || 'messages', tilt = opts.tilt == null ? -0.2 : opts.tilt, squash = opts.squash || 0.4;
    var labels = opts.labels == null ? 3 : opts.labels;
    var max = Math.max.apply(null, opts.items.map(function (d) { return d.value; }).concat([1]));
    var moons = opts.items.map(function (d, i) { return { d: d, a0: i * 2.39996, r: 3 + 11 * Math.sqrt(d.value / max), x: 0, y: 0, rx: 0, back: false }; });
    var cx = 0, cy = 0, R = 0, inner = 0, span = 0, hover = null, focus = null, loop;
    var pool = opts.images || [], chosen = pool.length ? pool[Math.floor(Math.random() * pool.length)] : null, img = null;
    if (chosen) {
      img = new Image();
      img.onload = function () { if (loop) loop.redraw(); };
      img.src = chosen.src;
      if (opts.credit) opts.credit.textContent = chosen.credit;
    }
    function layout(f) {
      var phone = f.w < 560, mid = f.w < 900;
      cx = f.w * (phone ? 0.56 : mid ? 0.76 : 0.74);
      cy = phone ? 124 : f.h * 0.47;
      R = (phone ? 44 : Math.min(f.h * 0.15, f.w * 0.09)) * (opts.bodyScale || 1);
      inner = R * 1.5;
      span = phone ? f.w * 0.42 : Math.min(f.w * (mid ? 0.42 : 0.26), f.h * 0.86);
    }
    function place(m, i, f) {
      var full = inner + (span - inner) * i / Math.max(1, moons.length - 1);
      var a = m.a0 + f.t * 0.32 * Math.pow(inner / full, 1.5), rx = full * f.enter;
      var ex = Math.cos(a) * rx, ey = Math.sin(a) * rx * squash, c = Math.cos(tilt), s = Math.sin(tilt);
      m.x = cx + ex * c - ey * s; m.y = cy + ex * s + ey * c; m.rx = rx; m.back = Math.sin(a) < 0;
    }
    function disc(ctx, m) {
      var share = Math.max(0, Math.min(1, m.d.share == null ? 1 : m.d.share));
      ctx.fillStyle = col.b; ctx.beginPath(); ctx.arc(m.x, m.y, m.r, 0, 6.2832); ctx.fill();
      ctx.fillStyle = col.a; ctx.beginPath(); ctx.moveTo(m.x, m.y); ctx.arc(m.x, m.y, m.r, -1.5708, -1.5708 + 6.2832 * share); ctx.closePath(); ctx.fill();
    }
    function tag(ctx, m, f, full) {
      var s = full ? m.d.name + ', ' + fmt.format(m.d.value) + ' ' + unit : m.d.name;
      ctx.font = (full ? '500 ' : '') + '13px "Hanken Grotesk", sans-serif';
      ctx.fillStyle = col.text;
      var w = ctx.measureText(s).width, inward = m.x >= cx && m.x + m.r + 8 + w > f.w - 8, left = m.x < cx || inward;
      if (inward && !full) return;
      if (m.x < cx && m.x - m.r - 8 - w < 8 && !full) return;
      ctx.textAlign = left ? 'right' : 'left';
      ctx.fillText(s, m.x + (left ? -(m.r + 8) : m.r + 8), m.y + 4);
    }
    function draw(ctx, f) {
      ctx.strokeStyle = col.line; ctx.lineWidth = 1; ctx.globalAlpha = 0.45;
      moons.forEach(function (m, i) { place(m, i, f); ctx.beginPath(); ctx.ellipse(cx, cy, Math.max(0.1, m.rx), Math.max(0.1, m.rx * squash), tilt, 0, 6.2832); ctx.stroke(); });
      ctx.globalAlpha = 1;
      moons.forEach(function (m) { if (m.back) disc(ctx, m); });
      ctx.save(); ctx.beginPath(); ctx.arc(cx, cy, R, 0, 6.2832); ctx.clip();
      if (img && img.complete && img.naturalWidth) ctx.drawImage(img, cx - R, cy - R, R * 2, R * 2);
      else { ctx.fillStyle = col.body; ctx.fillRect(cx - R, cy - R, R * 2, R * 2); }
      ctx.restore();
      moons.forEach(function (m) { if (!m.back) disc(ctx, m); });
      var on = hover || focus;
      if (f.w >= 900 && f.enter > 0.98) moons.slice(0, labels).forEach(function (m) { if (m !== on && Math.hypot(m.x - cx, m.y - cy) > R + m.r + 6) tag(ctx, m, f, false); });
      if (on) { ctx.strokeStyle = col.text; ctx.beginPath(); ctx.arc(on.x, on.y, on.r + 3, 0, 6.2832); ctx.stroke(); tag(ctx, on, f, true); }
    }
    function refresh() { loop.pause(!!(hover || focus)); loop.redraw(); }
    function hit(e) {
      var r = canvas.getBoundingClientRect(), x = e.clientX - r.left, y = e.clientY - r.top, best = null, near = 18;
      moons.forEach(function (m) { var d = Math.hypot(m.x - x, m.y - y) - m.r; if (d < near) { near = d; best = m; } });
      return best;
    }
    function pick(m) {
      if (opts.onSelect) opts.onSelect(m.d);
      canvas.dispatchEvent(new CustomEvent('xw:orbit-select', { bubbles: true, detail: m.d }));
    }
    function onMove(e) { hover = hit(e); canvas.style.cursor = hover ? 'pointer' : ''; refresh(); }
    function onLeave() { hover = null; canvas.style.cursor = ''; refresh(); }
    function onClick(e) { var m = hit(e); if (m) pick(m); }
    canvas.addEventListener('pointermove', onMove);
    canvas.addEventListener('pointerleave', onLeave);
    canvas.addEventListener('click', onClick);
    /* The canvas cannot take focus, so a visually hidden list gives keyboard and screen reader access. */
    var list = document.createElement('ul');
    list.className = 'xw-orbit__list';
    list.setAttribute('aria-label', opts.label || 'Items in the orbit');
    moons.forEach(function (m) {
      var li = document.createElement('li'), b = document.createElement('button');
      b.type = 'button';
      b.textContent = m.d.name + ', ' + fmt.format(m.d.value) + ' ' + unit;
      b.addEventListener('focus', function () { focus = m; refresh(); });
      b.addEventListener('blur', function () { focus = null; refresh(); });
      b.addEventListener('click', function () { pick(m); });
      li.appendChild(b); list.appendChild(li);
    });
    host.appendChild(list);
    loop = canvasLoop(canvas, draw, { onResize: layout });
    return { image: chosen, redraw: loop.redraw, body: function () { var b = canvas.getBoundingClientRect(); return { x: b.left + cx, y: b.top + cy, r: R }; }, destroy: function () { loop.destroy(); list.remove(); canvas.removeEventListener('pointermove', onMove); canvas.removeEventListener('pointerleave', onLeave); canvas.removeEventListener('click', onClick); } };
  }

  /* rankedBars: a list of bars that sorts itself. Bars grow when the list comes into view; when the values
     change, rows move to their new rank. Each row is a button. A row has one or two stacked values. */
  function rankedBars(el, opts) {
    var h = opts.rowHeight || 40, rows = {}, shown = false, selected = opts.selected, items = opts.items;
    var colors = opts.colors || ['var(--data-1)', 'var(--data-2)'];
    el.classList.add('xw-ranked');
    items.forEach(function (d) {
      var b = document.createElement('button');
      b.type = 'button'; b.className = 'xw-ranked__row';
      b.innerHTML = '<span class="xw-ranked__name"></span><span class="xw-bar"><span class="xw-bar__fill" style="background:' + colors[1] + '"></span><span class="xw-bar__fill xw-bar__fill--top" style="background:' + colors[0] + '"></span></span><span class="xw-ranked__value" data-value="0">0</span>';
      b.querySelector('.xw-ranked__name').textContent = d.name;
      b.addEventListener('click', function () { select(d.key, true); });
      el.appendChild(b); rows[d.key] = b;
    });
    el.style.height = items.length * h + 'px';
    function total(d) { return d.values.reduce(function (a, b) { return a + b; }, 0); }
    function render() {
      var sorted = items.map(function (d, i) { return { d: d, i: i, t: d.total != null ? d.total : total(d) }; }).sort(function (a, b) { return b.t - a.t || a.i - b.i; });
      var top = Math.max(1, sorted[0].t);
      sorted.forEach(function (s, i) {
        var r = rows[s.d.key], f = r.querySelectorAll('.xw-bar__fill'), a = (s.d.values[0] || 0) / top * 100, b = a + (s.d.values[1] || 0) / top * 100;
        r.style.transform = 'translateY(' + i * h + 'px)';
        f[1].style.transform = 'translateX(' + (shown ? a - 100 : -100) + '%)';
        f[0].style.transform = 'translateX(' + (shown ? b - 100 : -100) + '%)';
        countUp(r.querySelector('.xw-ranked__value'), shown ? s.t : 0, { decimals: 0 });
        r.setAttribute('aria-pressed', String(s.d.key === selected));
        r.setAttribute('aria-label', s.d.name + ', ' + s.t);
      });
    }
    function select(key, user) {
      selected = key; render();
      if (user && opts.onSelect) opts.onSelect(key);
    }
    render();
    var view = whenInView(el, function () { shown = true; render(); });
    return { update: function (next) { items = next; render(); }, select: function (key) { select(key, false); }, destroy: view.destroy };
  }

  /* unitChart: dots that each stand for one unit (default 1% of the total), grouped in columns.
     The dots arrive when the chart comes into view and move between groups when the values change. */
  function unitChart(el, opts) {
    var units = opts.units || 100, groups = opts.groups, shown = false, dots = [];
    var fmt = new Intl.NumberFormat('en-GB');
    el.classList.add('xw-units');
    el.style.setProperty('--xw-units-cols', groups.length);
    var head = document.createElement('div'), field = document.createElement('div');
    head.className = 'xw-units__head'; field.className = 'xw-units__field';
    field.setAttribute('aria-hidden', 'true');
    groups.forEach(function (g) {
      var c = document.createElement('div');
      c.innerHTML = '<p class="xw-units__name"></p><p class="xw-units__pct">0%</p><p class="xw-units__count"></p>';
      c.firstChild.textContent = g.name;
      head.appendChild(c);
    });
    el.appendChild(head); el.appendChild(field);
    var slow = ms('--xw-stagger', 28) / 5;
    for (var i = 0; i < units; i++) {
      var d = document.createElement('span');
      d.className = 'xw-units__dot';
      d.style.transitionDelay = reduced() ? '0ms' : Math.round(i * slow) + 'ms, 0ms';
      field.appendChild(d); dots.push(d);
    }
    function allot(vals) {
      var sum = vals.reduce(function (a, b) { return a + b; }, 0) || 1;
      var raw = vals.map(function (v) { return v * units / sum; }), out = raw.map(Math.floor);
      var left = units - out.reduce(function (a, b) { return a + b; }, 0);
      raw.map(function (r, i) { return [r - out[i], i]; }).sort(function (a, b) { return b[0] - a[0]; }).slice(0, left).forEach(function (p) { out[p[1]]++; });
      return out;
    }
    function render() {
      var vals = groups.map(function (g) { return g.value; }), sum = vals.reduce(function (a, b) { return a + b; }, 0), al = allot(vals);
      var W = field.clientWidth, gap = parseFloat(getComputedStyle(head).columnGap) || 0, n = groups.length;
      var gw = (W - gap * (n - 1)) / n, step = W < 500 ? 14 : 16, cols = Math.max(3, Math.floor(gw / step)), k = 0, rows = 0;
      groups.forEach(function (g, gi) {
        for (var j = 0; j < al[gi]; j++, k++) {
          var r = Math.floor(j / cols);
          rows = Math.max(rows, r + 1);
          dots[k].style.backgroundColor = g.color;
          dots[k].style.transform = shown ? 'translate(' + (gi * (gw + gap) + (j % cols) * step) + 'px,' + r * step + 'px)' : 'translate(' + W / 2 + 'px,-24px) scale(0)';
        }
        var c = head.children[gi], p = c.querySelector('.xw-units__pct'), pc = sum ? Math.round(g.value * 100 / sum) : 0;
        p.textContent = (shown ? pc : 0) + '%';
        c.querySelector('.xw-units__count').textContent = fmt.format(g.value) + ' ' + (opts.unit || 'messages');
      });
      field.style.height = rows * step + 'px';
    }
    render();
    var ro = typeof ResizeObserver === 'function' ? new ResizeObserver(render) : null;
    if (ro) ro.observe(field);
    var view = whenInView(el, function () { shown = true; render(); });
    return { update: function (next) { groups = next; render(); }, destroy: function () { view.destroy(); if (ro) ro.disconnect(); } };
  }

  /* bubbleMatrix: a real table where each cell holds a bubble and its number. Bubble area shows the value.
     The bubbles grow once, on a diagonal, when the table comes into view. */
  function bubbleMatrix(el, opts) {
    var fmt = new Intl.NumberFormat('en-GB'), max = 1, step = ms('--xw-stagger', 28);
    opts.rows.forEach(function (r) { r.values.forEach(function (v) { max = Math.max(max, v); }); });
    var t = document.createElement('table');
    t.className = 'xw-matrix';
    var head = '<thead><tr><th scope="col">' + (opts.corner || '') + '</th>' + opts.columns.map(function (c) { return '<th scope="col"></th>'; }).join('') + '</tr></thead>';
    t.innerHTML = head + '<tbody></tbody>';
    Array.prototype.forEach.call(t.tHead.rows[0].cells, function (c, i) { if (i) c.textContent = opts.columns[i - 1]; });
    var bubbles = [];
    opts.rows.forEach(function (r, ri) {
      var tr = t.tBodies[0].insertRow(), th = document.createElement('th');
      th.scope = 'row'; th.textContent = r.name; tr.appendChild(th);
      r.values.forEach(function (v, ci) {
        var td = tr.insertCell(), b = document.createElement('span'), n = document.createElement('span');
        b.className = 'xw-matrix__bubble'; b.setAttribute('aria-hidden', 'true');
        b.style.transitionDelay = reduced() ? '0ms' : (ri + ci) * step + 'ms';
        b.dataset.s = Math.sqrt(v / max).toFixed(3);
        n.className = 'xw-matrix__n'; n.textContent = fmt.format(v);
        td.appendChild(b); td.appendChild(n); bubbles.push(b);
      });
    });
    el.classList.add('xw-matrix-wrap');
    el.tabIndex = 0;
    el.setAttribute('role', 'region');
    el.setAttribute('aria-label', opts.label || 'Matrix, scrolls sideways on small screens');
    el.appendChild(t);
    var view = whenInView(el, function () { bubbles.forEach(function (b) { b.style.transform = 'scale(' + b.dataset.s + ')'; }); });
    return { destroy: view.destroy };
  }

  /* dumbbell: compares two values per row on one axis. The markers slide when the values change. */
  function dumbbell(el, opts) {
    var items = opts.items, shown = false, rows = [], suffix = opts.suffix == null ? '%' : opts.suffix;
    var names = opts.names || ['A', 'B'];
    el.classList.add('xw-dumbbell');
    el.innerHTML = '';
    items.forEach(function (d) {
      var r = document.createElement('div');
      r.className = 'xw-dumbbell__row';
      r.innerHTML = '<span class="xw-dumbbell__name"></span><span class="xw-dumbbell__track" aria-hidden="true"><span class="xw-dumbbell__line"></span><span class="xw-dumbbell__mark"><i style="background:var(--data-1)"></i></span><span class="xw-dumbbell__mark"><i style="background:var(--data-2)"></i></span></span><span class="xw-dumbbell__value"></span>';
      r.firstChild.textContent = d.name;
      el.appendChild(r); rows.push(r);
    });
    function render() {
      var max = opts.max || Math.max.apply(null, items.map(function (d) { return Math.max(d.a, d.b); }).concat([1])) * 1.08;
      items.forEach(function (d, i) {
        var r = rows[i], m = r.querySelectorAll('.xw-dumbbell__mark'), l = r.querySelector('.xw-dumbbell__line');
        var a = shown ? d.a / max * 100 : 0, b = shown ? d.b / max * 100 : 0, lo = Math.min(a, b), hi = Math.max(a, b);
        m[0].style.transform = 'translateX(' + a + '%)';
        m[1].style.transform = 'translateX(' + b + '%)';
        r.classList.toggle('is-tied', d.a === d.b);
        l.style.transform = 'translateX(' + lo + '%) scaleX(' + (hi - lo) / 100 + ')';
        r.querySelector('.xw-dumbbell__value').textContent = d.a + suffix + ' / ' + d.b + suffix;
        r.setAttribute('aria-label', d.name + ': ' + names[0] + ' ' + d.a + suffix + ', ' + names[1] + ' ' + d.b + suffix);
      });
    }
    render();
    var view = whenInView(el, function () { shown = true; render(); });
    return { update: function (next) { items = next; render(); }, destroy: view.destroy };
  }

  /* kineticTitle: each direct child span of the title is one line. Lines rise out of a mask, one after the
     other. Use it for the entrance, or with on: 'view' for a chapter opener. The text stays real text.
     With lensTitle, call this first, so the dark copy gets the same lines. */
  function kineticTitle(el, opts) {
    opts = opts || {};
    var anims = [], view = null;
    el.classList.add('xw-kinetic');
    var inners = Array.prototype.map.call(el.children, function (line) {
      var mask = document.createElement('span'), inner = document.createElement('span');
      mask.className = 'xw-kinetic__mask'; inner.className = 'xw-kinetic__line';
      while (line.firstChild) inner.appendChild(line.firstChild);
      mask.appendChild(inner); line.appendChild(mask);
      return inner;
    });
    function settle() {
      el.classList.remove('is-waiting');
      anims.forEach(function (a) { a.cancel(); });
      anims = [];
    }
    function play() {
      settle();
      if (reduced() || printing || !el.animate) return;
      var dur = ms('--xw-dur-reveal', 800), gap = opts.stagger || 90, ease = cssVar('--xw-ease-expressive') || 'ease-out';
      var count = Math.max(1, inners.length);
      Array.prototype.forEach.call(el.querySelectorAll('.xw-kinetic__line'), function (n, j) {
        anims.push(n.animate([{ transform: 'translateY(108%)' }, { transform: 'none' }], { duration: dur, delay: (opts.delay || 0) + (j % count) * gap, easing: ease, fill: 'backwards' }));
      });
    }
    window.addEventListener('beforeprint', settle);
    function destroy() {
      window.removeEventListener('beforeprint', settle);
      if (view) view.destroy();
      settle();
    }
    if (opts.on !== 'view') return { play: play, destroy: destroy };
    if (!reduced() && !printing) el.classList.add('is-waiting');
    view = whenInView(el, play);
    return { play: view.run, destroy: destroy };
  }

  /* scrambleText: letters pass through accented forms of themselves and settle from left to right.
     Assistive technology reads a hidden copy of the final text, and child elements stay in place. */
  function scrambleText(el, opts) {
    opts = opts || {};
    var raf = 0, view = null, marks = ['́', '̀', '̂', '̈', '̌', '̇', '̄'];
    var found = [], nodes = [], walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT), node;
    while ((node = walker.nextNode())) if (node.nodeValue.trim()) found.push(node);
    found.forEach(function (n) {
      var wrap = document.createElement('span'), sr = document.createElement('span'), visual = document.createElement('span');
      sr.className = 'xw-sr'; sr.textContent = n.nodeValue;
      visual.setAttribute('aria-hidden', 'true');
      n.parentNode.insertBefore(wrap, n);
      visual.appendChild(n); wrap.appendChild(sr); wrap.appendChild(visual);
      nodes.push({ node: n, text: n.nodeValue, wrap: wrap });
    });
    var total = nodes.reduce(function (sum, n) { return sum + n.text.length; }, 0);
    function restore() {
      cancelAnimationFrame(raf); raf = 0;
      nodes.forEach(function (n) { n.node.nodeValue = n.text; });
    }
    function run() {
      restore();
      if (reduced() || printing || !total) return;
      var dur = opts.duration || 700, t0 = performance.now();
      (function step(now) {
        var k = Math.max(0, Math.min(1, (now - t0) / dur)), fixed = Math.floor(k * total), at = 0;
        nodes.forEach(function (n) {
          var out = '';
          for (var i = 0; i < n.text.length; i++, at++) {
            var c = n.text[i];
            out += at >= fixed && /[a-z]/i.test(c) ? c + marks[(at + Math.floor(now / 70)) % marks.length] : c;
          }
          n.node.nodeValue = out;
        });
        if (k < 1) raf = requestAnimationFrame(step); else restore();
      })(t0);
    }
    window.addEventListener('beforeprint', restore);
    if (opts.on === 'hover') { el.addEventListener('pointerenter', run); el.addEventListener('focusin', run); }
    else if (opts.on === 'load') run();
    else view = whenInView(el, run);
    return {
      play: run,
      destroy: function () {
        restore();
        window.removeEventListener('beforeprint', restore);
        el.removeEventListener('pointerenter', run); el.removeEventListener('focusin', run);
        if (view) view.destroy();
        nodes.forEach(function (n) { n.wrap.parentNode.insertBefore(n.node, n.wrap); n.wrap.remove(); });
      }
    };
  }

  /* scrollChapters: sticky panels slide over each other. The covered panel recedes with the scroll.
     With GSAP ScrollTrigger on the page it drives the recede; without it a small native loop does. */
  function scrollChapters(el, opts) {
    opts = opts || {};
    var items = Array.prototype.slice.call(el.querySelectorAll(':scope > .xw-chapter')), raf = 0, fitRaf = 0, ctx = null, destroyed = false;
    var still = reduced(), useGsap = !still && opts.engine !== 'native' && !!(window.gsap && window.ScrollTrigger), useNative = !still && !useGsap;
    function inner(c) { return c.querySelector('.xw-chapter__inner'); }
    function clear() { items.forEach(function (c) { var n = inner(c); if (n) { n.style.transform = ''; n.style.opacity = ''; } }); }
    function fit() {
      var vh = window.innerHeight;
      items.forEach(function (c) { c.style.top = Math.min(0, vh - c.offsetHeight) + 'px'; });
    }
    function frame() {
      raf = 0;
      var vh = window.innerHeight;
      items.forEach(function (c, i) {
        var n = inner(c), next = items[i + 1], p = next && getComputedStyle(c).position === 'sticky' ? Math.max(0, Math.min(1, 1 - next.getBoundingClientRect().top / vh)) : 0;
        if (n) { n.style.transform = 'scale(' + (1 - 0.06 * p) + ')'; n.style.opacity = String(1 - 0.72 * p); }
      });
    }
    function onScroll() { if (!raf) raf = requestAnimationFrame(frame); }
    function build() {
      if (ctx) { ctx.revert(); ctx = null; }
      window.gsap.registerPlugin(window.ScrollTrigger);
      ctx = window.gsap.context(function () {
        items.slice(0, -1).forEach(function (c, i) {
          var n = inner(c);
          if (n && getComputedStyle(c).position === 'sticky') window.gsap.to(n, { scale: 0.94, opacity: 0.28, ease: 'none', scrollTrigger: { trigger: items[i + 1], start: 'top bottom', end: 'top top', scrub: true } });
        });
      }, el);
    }
    function refresh() {
      fitRaf = 0;
      if (destroyed || printing) return;
      fit();
      if (useNative) onScroll();
      if (useGsap) { build(); window.ScrollTrigger.refresh(); }
    }
    function queue() { if (!fitRaf) fitRaf = requestAnimationFrame(refresh); }
    function beforePrint() {
      cancelAnimationFrame(raf); raf = 0; cancelAnimationFrame(fitRaf); fitRaf = 0;
      if (ctx) { ctx.revert(); ctx = null; }
      clear();
      items.forEach(function (c) { c.style.top = ''; });
    }
    function afterPrint() {
      if (destroyed) return;
      fit();
      if (useGsap) build();
      if (useNative) frame();
    }
    fit();
    var ro = typeof ResizeObserver === 'function' ? new ResizeObserver(queue) : null;
    if (ro) items.forEach(function (c) { ro.observe(c); });
    if (document.fonts && document.fonts.ready) document.fonts.ready.then(queue);
    window.addEventListener('resize', queue);
    window.addEventListener('beforeprint', beforePrint);
    window.addEventListener('afterprint', afterPrint);
    el.setAttribute('data-xw-engine', still ? 'still' : useGsap ? 'gsap' : 'native');
    if (useGsap) build();
    if (useNative) { window.addEventListener('scroll', onScroll, { passive: true }); frame(); }
    return {
      destroy: function () {
        destroyed = true;
        cancelAnimationFrame(raf); cancelAnimationFrame(fitRaf);
        if (ctx) ctx.revert();
        if (ro) ro.disconnect();
        window.removeEventListener('scroll', onScroll); window.removeEventListener('resize', queue);
        window.removeEventListener('beforeprint', beforePrint); window.removeEventListener('afterprint', afterPrint);
        clear();
        items.forEach(function (c) { c.style.top = ''; });
        el.removeAttribute('data-xw-engine');
      }
    };
  }

  /* lensTitle: the title changes colour where it crosses a round body. A dark copy of the title is clipped
     to the circle, so the contrast is a design choice and not the result of a blend. */
  function lensTitle(title, source, opts) {
    opts = opts || {};
    var destroyed = false, timer = 0;
    title.classList.add('xw-lens');
    var copy = document.createElement('span');
    copy.className = 'xw-lens__copy'; copy.setAttribute('aria-hidden', 'true');
    copy.innerHTML = title.innerHTML;
    copy.inert = true;
    Array.prototype.forEach.call(copy.querySelectorAll('[id]'), function (n) { n.removeAttribute('id'); });
    Array.prototype.forEach.call(copy.querySelectorAll('a[href], button, input, select, textarea, [tabindex]'), function (n) { n.setAttribute('tabindex', '-1'); });
    title.appendChild(copy);
    function circle() {
      if (typeof source === 'function') return source();
      var r = source.getBoundingClientRect();
      return { x: r.left + r.width / 2, y: r.top + r.height / 2, r: Math.min(r.width, r.height) / 2 };
    }
    function update() {
      if (destroyed) return;
      var c = circle(), b = copy.getBoundingClientRect();
      if (!c || !b.width || !copy.offsetWidth || !copy.offsetHeight) return;
      var sx = b.width / copy.offsetWidth, sy = b.height / copy.offsetHeight;
      copy.style.clipPath = 'ellipse(' + c.r / sx + 'px ' + c.r / sy + 'px at ' + (c.x - b.left) / sx + 'px ' + (c.y - b.top) / sy + 'px)';
    }
    var ro = typeof ResizeObserver === 'function' ? new ResizeObserver(update) : null;
    if (ro) { ro.observe(title); if (source && source.nodeType === 1) ro.observe(source); }
    window.addEventListener('resize', update);
    window.addEventListener('scroll', update, { passive: true });
    update();
    if (document.fonts && document.fonts.ready) document.fonts.ready.then(update);
    timer = setTimeout(update, ms('--xw-dur-entrance', 1200) + 200);
    return {
      update: update,
      destroy: function () {
        destroyed = true;
        clearTimeout(timer);
        if (ro) ro.disconnect();
        window.removeEventListener('resize', update); window.removeEventListener('scroll', update);
        copy.remove();
        title.classList.remove('xw-lens');
      }
    };
  }

  /* pointerDetail: a large detail follows the pointer over a set of items with data-detail. Keyboard focus
     and touch show it beside the item, and Escape dismisses it. opts.output keeps the last value as text. */
  function pointerDetail(stage, opts) {
    opts = opts || {};
    var box = document.createElement('div'), x = 0, y = 0, tx = 0, ty = 0, raf = 0, dismissed = null, current = null, focused = null;
    box.className = 'xw-pointer-detail'; box.setAttribute('aria-hidden', 'true'); box.hidden = true;
    stage.classList.add('xw-pointer-stage'); stage.appendChild(box);
    function find(t) { var n = t && t.closest ? t.closest('[data-detail]') : null; return n && stage.contains(n) ? n : null; }
    function place() { box.style.transform = 'translate(' + x + 'px,' + y + 'px)'; }
    function tick() {
      raf = 0; x += (tx - x) * 0.18; y += (ty - y) * 0.18; place();
      if (Math.abs(tx - x) > 0.3 || Math.abs(ty - y) > 0.3) raf = requestAnimationFrame(tick);
    }
    function hide() { cancelAnimationFrame(raf); raf = 0; box.hidden = true; current = null; }
    function rest() { if (focused) beside(focused); else hide(); }
    function show(item) {
      var was = box.hidden;
      current = item;
      box.textContent = item.getAttribute('data-detail');
      box.hidden = false;
      if (opts.output) opts.output.textContent = item.getAttribute('data-detail');
      return was;
    }
    function clampTo(px, py, jump) {
      var r = stage.getBoundingClientRect();
      tx = Math.max(0, Math.min(Math.max(0, r.width - box.offsetWidth), px));
      ty = Math.max(0, Math.min(Math.max(0, r.height - box.offsetHeight), py));
      if (jump || reduced()) { x = tx; y = ty; place(); } else if (!raf) raf = requestAnimationFrame(tick);
    }
    function beside(item) {
      var r = item.getBoundingClientRect(), s = stage.getBoundingClientRect(), left = r.right - s.left + 12;
      show(item);
      if (left + box.offsetWidth > s.width) left = r.left - s.left - box.offsetWidth - 12;
      clampTo(left, r.top - s.top, true);
    }
    function onMove(e) {
      if (e.pointerType === 'touch') return;
      var item = find(e.target);
      if (item !== dismissed) dismissed = null;
      if (!item || item === dismissed) { rest(); return; }
      var jump = show(item), s = stage.getBoundingClientRect();
      clampTo(e.clientX - s.left + 20, e.clientY - s.top + 20, jump);
    }
    function onDown(e) { if (e.pointerType !== 'touch') return; var item = find(e.target); if (item) beside(item); else hide(); }
    function onFocus(e) { var item = find(e.target); focused = item; if (item) beside(item); }
    function onBlur() { focused = null; hide(); }
    function onKey(e) { if (e.key === 'Escape' && !box.hidden) { dismissed = current; focused = null; hide(); } }
    stage.addEventListener('pointermove', onMove); stage.addEventListener('pointerleave', rest);
    stage.addEventListener('focusin', onFocus); stage.addEventListener('focusout', onBlur);
    document.addEventListener('pointerdown', onDown); document.addEventListener('keydown', onKey);
    return {
      destroy: function () {
        cancelAnimationFrame(raf); box.remove();
        stage.removeEventListener('pointermove', onMove); stage.removeEventListener('pointerleave', rest);
        stage.removeEventListener('focusin', onFocus); stage.removeEventListener('focusout', onBlur);
        document.removeEventListener('pointerdown', onDown); document.removeEventListener('keydown', onKey);
      }
    };
  }

  /* glassField: glyphs float in space with lit, glass-like edges. WebGL, no library. It is decoration behind
     a title, so it stays aria-hidden. Without WebGL the canvas hides. With reduced motion it is one still frame. */
  function glassField(canvas, opts) {
    opts = opts || {};
    var glyphs = Array.from(opts.glyphs || 'XW'), n = Math.min(opts.count || 14, 32), cell = 256, cols = Math.ceil(Math.sqrt(glyphs.length));
    var gl = canvas.getContext('webgl', { alpha: true, premultipliedAlpha: true, antialias: true });
    var off = { redraw: noop, destroy: noop };
    if (!gl || gl.isContextLost()) { canvas.hidden = true; return off; }
    var atlas = document.createElement('canvas'), loop = null, ready = false, destroyed = false, tex = null;
    atlas.width = atlas.height = cols * cell;
    function shader(type, src) { var s = gl.createShader(type); if (!s) return null; gl.shaderSource(s, src); gl.compileShader(s); if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) { gl.deleteShader(s); return null; } return s; }
    var vs = shader(gl.VERTEX_SHADER, 'attribute vec2 p;attribute vec2 u;varying vec2 v;void main(){v=u;gl_Position=vec4(p,0.,1.);}');
    var fs = shader(gl.FRAGMENT_SHADER, 'precision mediump float;varying vec2 v;uniform sampler2D t;uniform vec2 l;uniform float e;float h(vec2 q){vec2 d=vec2(e*1.5,0.);return (texture2D(t,q).g*2.+texture2D(t,q+d).g+texture2D(t,q-d).g+texture2D(t,q+d.yx).g+texture2D(t,q-d.yx).g)/6.;}void main(){vec4 c=texture2D(t,v);if(c.r<.02)discard;vec3 n=normalize(vec3(h(v-vec2(e,0.))-h(v+vec2(e,0.)),h(v-vec2(0.,e))-h(v+vec2(0.,e)),.16));float r=pow(1.-n.z,1.5);float s=pow(max(dot(n,normalize(vec3(l,.7))),0.),18.);float a=c.r*clamp(r*.7+s*.8,0.,1.);gl_FragColor=vec4(vec3(.86,.9,.88)*a,a);}');
    var prog = vs && fs ? gl.createProgram() : null;
    if (prog) { gl.attachShader(prog, vs); gl.attachShader(prog, fs); gl.linkProgram(prog); }
    if (!prog || !gl.getProgramParameter(prog, gl.LINK_STATUS)) {
      if (prog) gl.deleteProgram(prog);
      if (vs) gl.deleteShader(vs);
      if (fs) gl.deleteShader(fs);
      canvas.hidden = true;
      return off;
    }
    gl.useProgram(prog);
    var buf = gl.createBuffer(), data = new Float32Array(n * 24), P = gl.getAttribLocation(prog, 'p'), U = gl.getAttribLocation(prog, 'u');
    gl.bindBuffer(gl.ARRAY_BUFFER, buf); gl.bufferData(gl.ARRAY_BUFFER, data, gl.DYNAMIC_DRAW);
    gl.enableVertexAttribArray(P); gl.vertexAttribPointer(P, 2, gl.FLOAT, false, 16, 0);
    gl.enableVertexAttribArray(U); gl.vertexAttribPointer(U, 2, gl.FLOAT, false, 16, 8);
    gl.enable(gl.BLEND); gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
    var L = gl.getUniformLocation(prog, 'l');
    gl.uniform1f(gl.getUniformLocation(prog, 'e'), 4 / atlas.width);
    function rnd(i, k) { var v = Math.sin(i * 127.1 + k * 311.7) * 43758.5453; return v - Math.floor(v); }
    var items = [];
    for (var i = 0; i < n; i++) items.push({ g: i % glyphs.length, x: rnd(i, 1), y: rnd(i, 2), s: 0.1 + rnd(i, 3) * 0.22, a: rnd(i, 4) * 6.28, va: (rnd(i, 5) - 0.5) * 0.12, vy: 0.004 + rnd(i, 6) * 0.01 });
    function buildAtlas() {
      if (destroyed || gl.isContextLost()) return;
      var c = atlas.getContext('2d'), small = document.createElement('canvas'), sc = small.getContext('2d');
      small.width = small.height = Math.round(atlas.width / 8);
      c.clearRect(0, 0, atlas.width, atlas.height);
      c.globalCompositeOperation = 'lighter'; c.textAlign = 'center'; c.textBaseline = 'middle';
      c.font = '400 ' + Math.round(cell * 0.78) + 'px "Hanken Grotesk", sans-serif';
      c.fillStyle = '#f00';
      glyphs.forEach(function (ch, i) { c.fillText(ch, (i % cols + 0.5) * cell, (Math.floor(i / cols) + 0.5) * cell); });
      sc.imageSmoothingEnabled = true; sc.drawImage(atlas, 0, 0, small.width, small.height);
      sc.globalCompositeOperation = 'source-in'; sc.fillStyle = '#0f0'; sc.fillRect(0, 0, small.width, small.height);
      c.imageSmoothingEnabled = true; c.imageSmoothingQuality = 'high'; c.drawImage(small, 0, 0, atlas.width, atlas.height);
      tex = gl.createTexture();
      gl.bindTexture(gl.TEXTURE_2D, tex);
      gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, false);
      gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, true);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, atlas);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      ready = true;
      if (loop) loop.redraw();
    }
    function draw(_, f) {
      if (gl.isContextLost()) return;
      gl.viewport(0, 0, canvas.width, canvas.height); gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT);
      if (!ready) return;
      var asp = f.w / Math.max(1, f.h), k = 0, uvs = 1 / cols;
      items.forEach(function (it) {
        var y = ((it.y + f.t * it.vy) % 1.3) - 0.15, cx = it.x * 2 - 1, cy = 1 - y * 2, rot = it.a + f.t * it.va, sz = it.s * f.enter;
        var co = Math.cos(rot) * sz, si = Math.sin(rot) * sz, u0 = (it.g % cols) * uvs, v0 = Math.floor(it.g / cols) * uvs;
        [[-1, -1, 0, 1], [1, -1, 1, 1], [1, 1, 1, 0], [-1, -1, 0, 1], [1, 1, 1, 0], [-1, 1, 0, 0]].forEach(function (q) {
          data[k++] = cx + (q[0] * co - q[1] * si) / asp; data[k++] = cy + q[0] * si + q[1] * co;
          data[k++] = u0 + q[2] * uvs; data[k++] = v0 + q[3] * uvs;
        });
      });
      gl.uniform2f(L, Math.cos(f.t * 0.3), Math.sin(f.t * 0.3));
      gl.bufferSubData(gl.ARRAY_BUFFER, 0, data); gl.drawArrays(gl.TRIANGLES, 0, n * 6);
    }
    function onLost() { ready = false; canvas.hidden = true; if (loop) loop.destroy(); }
    canvas.addEventListener('webglcontextlost', onLost);
    loop = canvasLoop(canvas, draw, { context: gl });
    if (document.fonts && document.fonts.load) document.fonts.load('400 64px "Hanken Grotesk"').then(buildAtlas, buildAtlas); else buildAtlas();
    return {
      redraw: loop.redraw,
      destroy: function () {
        destroyed = true; ready = false;
        loop.destroy();
        canvas.removeEventListener('webglcontextlost', onLost);
        if (!gl.isContextLost()) {
          gl.useProgram(null); gl.disableVertexAttribArray(P); gl.disableVertexAttribArray(U);
          gl.bindBuffer(gl.ARRAY_BUFFER, null); gl.bindTexture(gl.TEXTURE_2D, null);
        }
        if (tex) gl.deleteTexture(tex);
        gl.deleteBuffer(buf); gl.deleteProgram(prog); gl.deleteShader(vs); gl.deleteShader(fs);
      }
    };
  }

  /* motionToggle: a visible Pause motion button for pages with motion that lasts longer than 5 seconds
     (WCAG 2.2.2). It sets data-xw-motion on <html>, stops canvas loops and CSS spins, and remembers the choice. */
  function motionToggle(btn) {
    var key = 'xw-motion';
    function label() {
      var p = motionPaused();
      btn.setAttribute('aria-pressed', String(p));
      btn.textContent = 'Pause motion';
    }
    function set(p, keep) {
      if (p) root.setAttribute('data-xw-motion', 'paused'); else root.removeAttribute('data-xw-motion');
      if (keep) { try { localStorage.setItem(key, p ? 'paused' : 'on'); } catch (e) { /* Storage can be blocked. */ } }
      label();
      document.dispatchEvent(new CustomEvent('xw:motion', { detail: { paused: p } }));
    }
    function onClick() { set(!motionPaused(), true); }
    try { if (localStorage.getItem(key) === 'paused') set(true, false); } catch (e) { /* Storage can be blocked. */ }
    if (reduced()) btn.hidden = true;
    label();
    btn.addEventListener('click', onClick);
    return { destroy: function () { btn.removeEventListener('click', onClick); } };
  }

  /* orbitDiagram: dotted rings joined by lines show how a few things relate. Rings arrive once on view,
     then their dots turn slowly. */
  function orbitDiagram(el, opts) {
    var nodes = opts.nodes, W = 800, H = opts.height || 520, n = nodes.length, r = opts.ring || 92, R = Math.min(W, H) / 2 - r - 8, NS = 'http://www.w3.org/2000/svg';
    var pts = nodes.map(function (_, i) { var a = -Math.PI / 2 + i * 2 * Math.PI / n; return { x: W / 2 + Math.cos(a) * R * 1.25, y: H / 2 + Math.sin(a) * R }; });
    function add(p, name, attrs) { var e = document.createElementNS(NS, name); Object.keys(attrs).forEach(function (k) { e.setAttribute(k, attrs[k]); }); p.appendChild(e); return e; }
    var svg = add(el, 'svg', { viewBox: '0 0 ' + W + ' ' + H, role: 'img', 'aria-label': opts.label || nodes.join(', '), class: 'xw-orbit-diagram' });
    pts.forEach(function (a, i) {
      if (n < 2 || (n === 2 && i === 1)) return;
      var b = pts[(i + 1) % n], dx = b.x - a.x, dy = b.y - a.y, d = Math.hypot(dx, dy);
      if (d <= 2 * (r + 14)) return;
      var g = (r + 14) / d;
      var ln = add(svg, 'line', { x1: a.x + dx * g, y1: a.y + dy * g, x2: b.x - dx * g, y2: b.y - dy * g, class: 'xw-orbit-diagram__link' });
      ln.style.transitionDelay = (i + n) * ms('--xw-stagger', 28) * 3 + 'ms';
    });
    var groups = nodes.map(function (name, i) {
      var g = add(svg, 'g', { class: 'xw-orbit-diagram__node', transform: 'translate(' + pts[i].x + ' ' + pts[i].y + ')' });
      var inner = add(g, 'g', { class: 'xw-orbit-diagram__in' });
      inner.style.transitionDelay = i * ms('--xw-stagger', 28) * 3 + 'ms';
      add(inner, 'circle', { r: r, class: 'xw-orbit-diagram__ring' });
      var t = add(inner, 'text', { class: 'xw-orbit-diagram__name', 'text-anchor': 'middle', y: 5 });
      t.textContent = name;
      return g;
    });
    if (opts.still) el.classList.add('is-still');
    var view = whenInView(el, function () { el.classList.add('is-on'); });
    return { nodes: groups, destroy: function () { view.destroy(); svg.remove(); el.classList.remove('is-on', 'is-still'); } };
  }

  window.XWSpace = Object.assign(window.XWSpace || {}, {
    starfield: starfield,
    countUp: countUp,
    panel: panel,
    explorer: explorer,
    heroEntrance: heroEntrance,
    staggeredMenu: staggeredMenu,
    themeToggle: themeToggle,
    reportEntrance: reportEntrance,
    sectionNav: sectionNav,
    meters: meters,
    compactCharts: compactCharts,
    whenInView: whenInView,
    fadeSwap: fadeSwap,
    canvasLoop: canvasLoop,
    dataOrbit: dataOrbit,
    rankedBars: rankedBars,
    unitChart: unitChart,
    bubbleMatrix: bubbleMatrix,
    dumbbell: dumbbell,
    kineticTitle: kineticTitle,
    scrambleText: scrambleText,
    scrollChapters: scrollChapters,
    lensTitle: lensTitle,
    pointerDetail: pointerDetail,
    glassField: glassField,
    orbitDiagram: orbitDiagram,
    motionToggle: motionToggle
  });
})();
