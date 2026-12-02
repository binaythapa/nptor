/* Lightweight accessible hero carousel for NPTOR Marketplace homepage */
document.addEventListener("DOMContentLoaded", function () {
  const root = document.querySelector("[data-hero-carousel]");
  if (!root) return;

  const slides = Array.from(root.querySelectorAll("[data-hero-slide]"));
  const dots = Array.from(root.querySelectorAll("[data-hero-dot]"));
  const prevBtn = root.querySelector("[data-hero-prev]");
  const nextBtn = root.querySelector("[data-hero-next]");
  if (slides.length <= 1) return;

  let activeIndex = 0;
  let timer = null;
  const reducedMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  function showSlide(index, moveTabFocus) {
    activeIndex = (index + slides.length) % slides.length;
    slides.forEach((slide, idx) => {
      const isActive = idx === activeIndex;
      slide.hidden = !isActive;
      slide.classList.toggle("is-active", isActive);
    });
    dots.forEach((dot, idx) => {
      const isActive = idx === activeIndex;
      dot.classList.toggle("is-active", isActive);
      dot.setAttribute("aria-selected", String(isActive));
      dot.setAttribute("tabindex", isActive ? "0" : "-1");
      if (isActive && moveTabFocus) {
        dot.focus();
      }
    });
  }

  function startAuto() {
    if (reducedMotion) return;
    stopAuto();
    timer = window.setInterval(() => showSlide(activeIndex + 1, false), 6500);
  }

  function stopAuto() {
    if (timer) {
      window.clearInterval(timer);
      timer = null;
    }
  }

  if (prevBtn) prevBtn.addEventListener("click", () => { showSlide(activeIndex - 1, false); startAuto(); });
  if (nextBtn) nextBtn.addEventListener("click", () => { showSlide(activeIndex + 1, false); startAuto(); });
  dots.forEach((dot, idx) => {
    dot.addEventListener("click", () => { showSlide(idx, false); startAuto(); });
    dot.addEventListener("keydown", (event) => {
      if (event.key === "ArrowRight") {
        event.preventDefault();
        showSlide(idx + 1, true);
        stopAuto();
      } else if (event.key === "ArrowLeft") {
        event.preventDefault();
        showSlide(idx - 1, true);
        stopAuto();
      } else if (event.key === "Home") {
        event.preventDefault();
        showSlide(0, true);
        stopAuto();
      } else if (event.key === "End") {
        event.preventDefault();
        showSlide(slides.length - 1, true);
        stopAuto();
      }
    });
  });

  root.addEventListener("mouseenter", stopAuto);
  root.addEventListener("mouseleave", startAuto);
  root.addEventListener("focusin", stopAuto);
  root.addEventListener("focusout", startAuto);

  startAuto();
});
