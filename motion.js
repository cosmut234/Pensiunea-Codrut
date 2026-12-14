// The page stays readable if the optional motion files never load.
(() => {
  if (matchMedia("(prefers-reduced-motion: reduce)").matches || navigator.connection?.saveData) return;

  const load = (file, ready) => {
    const script = document.createElement("script");
    script.src = "vendor/" + file + ".min.js";
    script.onload = ready;
    document.head.append(script);
  };

  function animate() {
    const { gsap, ScrollTrigger } = window;
    if (!gsap || !ScrollTrigger) return;
    gsap.registerPlugin(ScrollTrigger);
    const media = gsap.matchMedia();
    media.add("(min-width: 961px) and (prefers-reduced-motion: no-preference)", () => {
      document.querySelectorAll(".pause").forEach(scene => {
        gsap.timeline({
          scrollTrigger: { trigger: scene, start: "top bottom", end: "bottom top", scrub: .5 },
          defaults: { ease: "none" }
        })
          .fromTo(scene.querySelector("img"), { yPercent: -3, scale: 1.07 }, { yPercent: 3 })
          .fromTo(scene.querySelector("h2"), { y: 10 }, { y: -10 }, 0);
      });
    });
  }

  const reduced = matchMedia("(prefers-reduced-motion: reduce)");
  function draw(section) {
    section.querySelector(".flourish path")?.animate(
      { strokeDasharray: ["185", "185"], strokeDashoffset: [185, 0] },
      { duration: 1150, easing: "cubic-bezier(.65,0,.35,1)" }
    );
  }

  function reveal(selector, threshold, play) {
    const section = document.querySelector(selector);
    if (!section) return;
    const observer = new IntersectionObserver(([entry]) => {
      if (!entry.isIntersecting) return;
      observer.disconnect();
      if (!reduced.matches) play(section);
    }, { rootMargin: "0px 0px -" + Math.round(innerHeight * (1 - threshold)) + "px" });
    observer.observe(section);
  }

  window.addEventListener("load", () => {
    // Only the wide layout uses scroll-linked parallax.
    const wide = matchMedia("(min-width: 961px)");
    const parallax = () => load("gsap", () => load("ScrollTrigger", animate));
    if (wide.matches) parallax();
    else wide.addEventListener("change", parallax, { once: true });

    if (!Element.prototype.animate || !window.IntersectionObserver || reduced.matches) return;
    if (scrollY < 40) draw(document.querySelector(".hero"));
    reveal(".dusk", .65, draw);
    reveal(".trail", .85, section => {
      section.querySelector("img")?.animate(
        { opacity: [.55, 1], transform: ["translateY(16px)", "translateY(0)"] },
        { duration: 1000, easing: "cubic-bezier(.33,1,.68,1)" }
      );
    });
  }, { once: true });
})();
