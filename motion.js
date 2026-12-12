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
    media.add("(prefers-reduced-motion: no-preference)", () => {
      if (scrollY < 40) {
        gsap.from(".hero .flourish path", {
          strokeDasharray: 185, strokeDashoffset: 185, duration: 1.15,
          ease: "power2.inOut", clearProps: "strokeDasharray,strokeDashoffset"
        });
      }
      gsap.from(".album .print", {
        scrollTrigger: { trigger: ".album", start: "top 88%", once: true },
        y: 24, duration: .85, ease: "power2.out", stagger: .13, clearProps: "transform"
      });
      gsap.from(".trail img", {
        scrollTrigger: { trigger: ".trail", start: "top 85%", once: true },
        opacity: .55, y: 16, duration: 1, ease: "power2.out", clearProps: "opacity,transform"
      });
      gsap.from(".dusk .flourish path", {
        scrollTrigger: { trigger: ".dusk", start: "top 65%", once: true },
        strokeDasharray: 185, strokeDashoffset: 185, duration: 1.15,
        ease: "power2.inOut", clearProps: "strokeDasharray,strokeDashoffset"
      });
    });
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

  window.addEventListener("load", () => load("gsap", () => load("ScrollTrigger", animate)), { once: true });
})();
