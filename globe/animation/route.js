// Durations in milliseconds. Both vehicles meet at the same width at a transfer.
const shrinkTime = 620;
const growTime = 520;
const clamp = t => Math.max(0, Math.min(1, t));
const ease = t => t * t * (3 - 2 * t);

function flightGuide(track) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  const arc = document.createElementNS(ns, "path");
  svg.append(arc);
  track.append(svg);
  return arc;
}

function transfer(leg, time) {
  const remaining = leg.travel - time;
  const grow = leg.first ? 1 : clamp(time / growTime);
  const shrink = leg.last ? 1 : clamp(remaining / shrinkTime);
  // A small overshoot settles back to full size without a jump in velocity.
  const pop = grow < .75 ? 1.04 * ease(grow / .75) : 1 + .04 * ease((1 - grow) / .25);
  const scale = leg.small + (1 - leg.small) * pop * ease(shrink);
  const fadeIn = leg.first ? 1 : ease(clamp(time / 330));
  const fadeOut = leg.last ? 1 : ease(clamp(1 + remaining / 140));
  return { scale, opacity: fadeIn * fadeOut };
}

function pose(leg, progress, scale) {
  if (!leg.arc) {
    const x = leg.from + (leg.to - leg.from) * progress;
    return { x, y: -3 * scale, pitch: 0, gear: 0 };
  }

  // Sample the actual dotted path at the cabin windows. At either end the
  // wheels meet the runway before the center of the plane reaches ground level.
  const point = leg.arc.getPointAtLength(progress * leg.arcLength);
  const clearance = leg.cabinHeight * scale;
  const height = -point.y - clearance;
  const gear = ease(clamp(height / 14));
  const pitch = -8 - gear * (progress < .5 ? 19 : 12) * Math.sin(2 * Math.PI * progress);
  const lift = height < 4 ? Math.max(0, height + 4) ** 2 / 16 : height;
  return { x: point.x, y: -clearance - lift, pitch, gear };
}

export default function render({ parentElement, data }) {
  const { modes, cities, images } = data;
  const scene = parentElement.querySelector(".scene");
  const path = scene.querySelector(".path");
  const sky = scene.querySelector(".sky");
  const button = scene.querySelector("button");
  const reduced = matchMedia("(prefers-reduced-motion: reduce)");

  function add(parent, className) {
    const element = document.createElement("div");
    element.className = className;
    parent.append(element);
    return element;
  }

  path.replaceChildren();
  sky.style.setProperty("--stops", cities.length);
  for (const cloud of scene.querySelectorAll(".cloud")) cloud.src = images.cloud;

  let duration = 0;
  const legs = modes.map((mode, i) => {
    const segment = add(path, "segment " + mode);
    const track = add(segment, "track");
    const arc = mode === "flight" ? flightGuide(track) : null;
    const shadow = add(segment, "shadow");
    const vehicle = add(segment, "vehicle");
    const image = new Image();
    image.alt = "";
    image.src = images[mode];
    vehicle.append(image);
    const start = duration;
    const travel = (modes.length === 1 ? 2300 : 1750) + (arc ? 700 : 0);
    duration += travel;
    return { shadow, vehicle, arc, start, travel, first: i === 0, last: i === modes.length - 1 };
  });
  const stops = cities.map((city, i) => {
    const stop = add(path, "stop");
    const label = add(path, "city");
    label.textContent = city;
    label.title = city;
    label.style.left = stop.style.left = (100 * i / legs.length) + "%";
    return { stop, label };
  });

  stops[0].stop.classList.add("arrived");
  let elapsed = reduced.matches ? duration : (scene.elapsed ?? 0);
  let frame, lastTime;
  let playing = elapsed < duration && !scene.paused;
  let visible = false;

  function draw() {
    scene.elapsed = elapsed;
    legs.forEach((leg, i) => {
      const { vehicle, shadow, start, travel, arc } = leg;
      const time = elapsed - start;
      const t = clamp(time / travel);
      const { scale, opacity } = transfer(leg, time);
      const { x, y, pitch, gear } = pose(leg, ease(t), scale);
      vehicle.style.opacity = opacity;
      vehicle.style.transform = `translate(${x}px, ${y}px) translate(-50%, ${arc ? 36 : 0}%) rotate(${pitch}deg) scale(${scale})`;
      if (arc) vehicle.style.setProperty("--gear", gear);
      shadow.style.opacity = opacity * (1 - .84 * gear);
      shadow.style.transform = `translateX(${x}px) translateX(-50%) scale(${scale * (1 - .45 * gear)})`;
      stops[i + 1].stop.classList.toggle("arrived", t === 1);
    });
  }

  function layout() {
    const width = path.getBoundingClientRect().width;
    if (!width) return;
    const length = width / legs.length;
    const margin = (sky.clientWidth - width) / 2;
    const lift = Math.min(67, length * .31);
    sky.style.setProperty("--plane-limit", Math.max(1, 2 * margin - 10) + "px");
    // Keep endpoint labels inside the card and alternate rows when space is tight.
    let stagger = false;
    stops.forEach(({ label }, i) => {
      const inset = Math.max(0, label.offsetWidth / 2 + 5 - margin);
      label.style.marginLeft = (i === 0 ? inset : i === legs.length ? -inset : 0) + "px";
      if (label.offsetWidth + 6 > length) stagger = true;
    });
    sky.classList.toggle("stagger", stagger);
    let height = 0;
    legs.forEach(leg => {
      const width = leg.vehicle.offsetWidth;
      leg.small = Math.min(18, length * .16) / width;
      leg.from = leg.first ? width / 2 - Math.min(margin - 6, width * .3) : 0;
      leg.to = leg.last ? length - width / 2 - 4 : length;
      if (leg.arc) {
        leg.arc.setAttribute("d", `M0 0 A${length / 2} ${lift} 0 0 1 ${length} 0`);
        leg.arcLength = leg.arc.getTotalLength();
        leg.cabinHeight = leg.vehicle.offsetHeight * .36;
      }
      height = Math.max(height, (leg.arc ? lift : 0) + width * .47);
    });
    sky.style.setProperty("--height", Math.ceil(height + Math.min(43, sky.clientWidth * .08)) + "px");
    draw();
  }

  function tick(now) {
    elapsed = Math.min(duration, elapsed + (now - (lastTime ?? now)));
    lastTime = now;
    draw();
    if (elapsed < duration) frame = requestAnimationFrame(tick);
    else {
      playing = false;
      update();
    }
  }

  function update() {
    cancelAnimationFrame(frame);
    lastTime = null;
    const action = playing ? "Pause" : elapsed < duration ? "Resume" : "Replay";
    button.dataset.action = action;
    button.querySelector("span").textContent = action;
    button.setAttribute("aria-label", action + " route animation");
    if (visible && playing) frame = requestAnimationFrame(tick);
  }

  button.onclick = () => {
    if (elapsed === duration) elapsed = 0;
    playing = !playing;
    scene.paused = !playing;
    update();
  };
  const resize = new ResizeObserver(layout);
  resize.observe(sky);
  for (const leg of legs) if (leg.arc) resize.observe(leg.vehicle);
  const viewport = new IntersectionObserver(([entry]) => {
    visible = entry.intersectionRatio >= .5;
    update();
  }, { threshold: .5 });
  viewport.observe(sky);
  layout();
  update();
  return () => {
    resize.disconnect();
    viewport.disconnect();
    cancelAnimationFrame(frame);
    button.onclick = null;
  };
}
