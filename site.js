document.documentElement.classList.add("js");

(function () {
  "use strict";

  const header = document.querySelector("[data-header]");
  const menuButton = document.querySelector("[data-menu-toggle]");
  const mobileMenu = document.querySelector("[data-mobile-menu]");
  const isEnglish = document.documentElement.lang.toLowerCase().startsWith("en");
  const menuLabels = isEnglish
    ? { open: "Open menu", close: "Close menu" }
    : { open: "Deschide meniul", close: "Închide meniul" };

  const updateHeader = () => {
    if (!header) return;
    header.classList.toggle("is-scrolled", document.body.matches(".article-page, .guide-page, .commercial-page") || window.scrollY > 24);
  };

  const closeMenu = (restoreFocus = false) => {
    if (!menuButton || !mobileMenu || !header) return;
    const wasOpen = menuButton.getAttribute("aria-expanded") === "true";
    menuButton.setAttribute("aria-expanded", "false");
    menuButton.setAttribute("aria-label", menuLabels.open);
    mobileMenu.hidden = true;
    header.classList.remove("is-open");
    document.body.classList.remove("menu-open");
    if (restoreFocus && wasOpen) menuButton.focus();
  };

  if (menuButton && mobileMenu && header) {
    menuButton.addEventListener("click", () => {
      const shouldOpen = menuButton.getAttribute("aria-expanded") !== "true";
      menuButton.setAttribute("aria-expanded", String(shouldOpen));
      menuButton.setAttribute("aria-label", shouldOpen ? menuLabels.close : menuLabels.open);
      mobileMenu.hidden = !shouldOpen;
      header.classList.toggle("is-open", shouldOpen);
      document.body.classList.toggle("menu-open", shouldOpen);
      if (shouldOpen) {
        window.requestAnimationFrame(() => mobileMenu.querySelector("a, button")?.focus());
      }
    });

    mobileMenu.querySelectorAll("a").forEach((link) => {
      link.addEventListener("click", () => closeMenu(true));
    });
  }

  window.addEventListener("scroll", updateHeader, { passive: true });
  window.addEventListener("resize", () => {
    if (window.innerWidth > 960) closeMenu();
  });
  document.addEventListener("keydown", (event) => {
    if (!menuButton || !mobileMenu || mobileMenu.hidden) return;
    if (event.key === "Escape") {
      event.preventDefault();
      closeMenu(true);
      return;
    }
    if (event.key !== "Tab") return;

    const focusable = [menuButton, ...mobileMenu.querySelectorAll("a[href], button:not([disabled])")];
    const first = focusable[0];
    const last = focusable[focusable.length - 1];
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first.focus();
    }
  });
  updateHeader();

  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const revealItems = document.querySelectorAll("[data-reveal]");

  if (reducedMotion || !("IntersectionObserver" in window)) {
    revealItems.forEach((item) => item.classList.add("is-visible"));
  } else {
    const observer = new IntersectionObserver(
      (entries) => {
        entries.forEach((entry) => {
          if (entry.isIntersecting) {
            entry.target.classList.add("is-visible");
            observer.unobserve(entry.target);
          }
        });
      },
      { rootMargin: "0px 0px -8%", threshold: 0.12 }
    );
    revealItems.forEach((item) => observer.observe(item));
  }

  const dialog = document.querySelector("[data-gallery-dialog]");
  const dialogImage = dialog?.querySelector("[data-dialog-image]");
  const dialogCaption = dialog?.querySelector("[data-dialog-caption]");
  const dialogClose = dialog?.querySelector("[data-dialog-close]");
  const galleryItems = document.querySelectorAll("[data-gallery-item]");

  if (dialog && dialogImage && dialogCaption && dialogClose) {
    galleryItems.forEach((item) => {
      item.addEventListener("click", () => {
        const image = item.querySelector("img");
        if (!image) return;
        dialogImage.src = image.currentSrc || image.src;
        dialogImage.alt = image.alt;
        dialogCaption.textContent = item.dataset.caption || image.alt;
        dialog.showModal();
      });
    });

    dialogClose.addEventListener("click", () => dialog.close());
    dialog.addEventListener("click", (event) => {
      if (event.target === dialog) dialog.close();
    });
  }

  document.querySelectorAll("[data-current-year]").forEach((node) => {
    node.textContent = String(new Date().getFullYear());
  });

  // All contact events go through the visitor's current analytics choice.
  const sendAnalyticsEvent = (eventName, parameters) => {
    try {
      window.codrutAnalytics?.track(eventName, parameters);
    } catch (error) {
      console.warn("Analytics event could not be recorded.", error);
    }
  };

  const trackContact = (eventName, contactMethod) => {
    sendAnalyticsEvent(eventName, {
      contact_method: contactMethod,
      page_path: window.location.pathname,
      page_language: document.documentElement.lang || "ro",
    });
  };

  const bookingCopy = isEnglish ? {
    title: "Check availability", intro: "Choose your dates, then send the prepared message in WhatsApp. Your host will reply with availability and the total price.",
    close: "Close", arrival: "Check-in", departure: "Check-out", adults: "Adults", children: "Children",
    stay: "Accommodation", unsure: "I haven’t decided yet", double: "Double room", family: "Family room",
    whole: "Whole guesthouse", wholeNote: "Whole guesthouse bookings have a two-night minimum.",
    hotTub: "I’m interested in the hot tub", submit: "Continue to WhatsApp",
    greeting: "Hello! I’d like to check availability at Pensiunea Codruț.",
    hotTubMessage: "Please also let me know the availability and price of the hot tub.",
  } : {
    title: "Verifică disponibilitatea", intro: "Alege perioada, apoi trimite mesajul pregătit în WhatsApp. Gazda îți răspunde cu disponibilitatea și prețul total.",
    close: "Închide", arrival: "Sosire", departure: "Plecare", adults: "Adulți", children: "Copii",
    stay: "Tipul de cazare", unsure: "Încă nu m-am hotărât", double: "Cameră dublă", family: "Cameră de familie",
    whole: "Pensiunea întreagă", wholeNote: "Pentru pensiunea întreagă, sejurul minim este de două nopți.",
    hotTub: "Mă interesează și ciubărul", submit: "Continuă pe WhatsApp",
    greeting: "Bună ziua! Aș dori să verific disponibilitatea la Pensiunea Codruț.",
    hotTubMessage: "Mă interesează și ciubărul. Îmi puteți spune dacă este disponibil și cât costă?",
  };

  const dateValue = (date) => [date.getFullYear(), date.getMonth() + 1, date.getDate()]
    .map(part => String(part).padStart(2, "0")).join("-");
  const dateFormatter = new Intl.DateTimeFormat(isEnglish ? "en-GB" : "ro-RO", {
    day: "numeric", month: "long", year: "numeric", timeZone: "UTC",
  });

  let bookingDialog;
  let bookingOpener;
  let prepareBooking;
  const openBooking = (link) => {
    const copy = bookingCopy;
    if (!bookingDialog) {
      bookingDialog = document.createElement("dialog");
      bookingDialog.className = "booking-dialog";
      bookingDialog.setAttribute("aria-labelledby", "booking-title");
      bookingDialog.setAttribute("aria-describedby", "booking-intro");
      bookingDialog.innerHTML = `
        <form class="booking-form" method="dialog">
          <header class="booking-header">
            <div>
              <h2 id="booking-title">${copy.title}</h2>
              <p id="booking-intro">${copy.intro}</p>
            </div>
            <button class="booking-close" type="button" aria-label="${copy.close}">×</button>
          </header>
          <div class="booking-grid">
            <label>${copy.arrival}<input name="arrival" type="date" required></label>
            <label>${copy.departure}<input name="departure" type="date" required></label>
            <label>${copy.adults}<input name="adults" type="number" min="1" max="22" value="2" required></label>
            <label>${copy.children}<input name="children" type="number" min="0" max="6" value="0" required></label>
          </div>
          <label>${copy.stay}
            <select name="stay" aria-describedby="booking-whole-note">
              <option value="unsure">${copy.unsure}</option>
              <option value="double">${copy.double}</option>
              <option value="family">${copy.family}</option>
              <option value="whole">${copy.whole}</option>
            </select>
          </label>
          <p id="booking-whole-note" class="booking-hint" hidden>${copy.wholeNote}</p>
          <label class="booking-check"><input name="hotTub" type="checkbox">${copy.hotTub}</label>
          <button class="button button--primary booking-submit" type="submit">${copy.submit}</button>
        </form>`;
      document.body.append(bookingDialog);

      const form = bookingDialog.querySelector("form");
      const { arrival, departure, stay } = form.elements;
      const wholeNote = bookingDialog.querySelector("#booking-whole-note");
      const updateDeparture = () => {
        const earliest = arrival.value ? new Date(`${arrival.value}T12:00:00`) : new Date();
        const nights = stay.value === "whole" ? 2 : 1;
        earliest.setDate(earliest.getDate() + nights);
        departure.min = dateValue(earliest);
        wholeNote.hidden = nights === 1;
      };

      arrival.addEventListener("input", updateDeparture);
      stay.addEventListener("change", updateDeparture);
      bookingDialog.querySelector(".booking-close").addEventListener("click", () => bookingDialog.close());
      bookingDialog.addEventListener("click", (event) => {
        if (event.target === bookingDialog) bookingDialog.close();
      });
      bookingDialog.addEventListener("close", () => {
        (bookingOpener?.getClientRects().length ? bookingOpener : menuButton)?.focus();
      });

      form.addEventListener("submit", (event) => {
        event.preventDefault();
        const values = new FormData(form);
        const message = [
          copy.greeting,
          `${copy.arrival}: ${dateFormatter.format(new Date(values.get("arrival")))}`,
          `${copy.departure}: ${dateFormatter.format(new Date(values.get("departure")))}`,
          `${copy.adults}: ${values.get("adults")} · ${copy.children}: ${values.get("children")}`,
          `${copy.stay}: ${stay.selectedOptions[0].textContent}`,
        ];
        if (values.has("hotTub")) message.push(copy.hotTubMessage);
        const destination = new URL(bookingOpener.href);
        destination.searchParams.set("text", message.join("\n"));
        trackContact("availability_form_complete", "whatsapp");
        trackContact("click_whatsapp", "whatsapp");
        window.location.assign(destination.href);
      });
      prepareBooking = (opener) => {
        arrival.min = dateValue(new Date());
        stay.value = opener.dataset.booking || "unsure";
        form.elements.hotTub.checked = opener.hasAttribute("data-booking-hot-tub");
        updateDeparture();
      };
    }
    bookingOpener = link;
    prepareBooking(link);
    bookingDialog.showModal();
    trackContact("availability_open", "whatsapp");
  };

  const supportsBookingDialog = typeof window.HTMLDialogElement?.prototype.showModal === "function";
  if (supportsBookingDialog) {
    document.querySelectorAll("[data-booking]").forEach(link => link.setAttribute("aria-haspopup", "dialog"));
  }

  document.addEventListener("click", (event) => {
    if (!(event.target instanceof Element)) return;
    const link = event.target.closest("a[href]");
    if (!link) return;

    if (supportsBookingDialog && link.hasAttribute("data-booking") &&
        !event.defaultPrevented && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey) {
      event.preventDefault();
      openBooking(link);
      return;
    }

    const href = link.href;
    let eventName = "";
    let contactMethod = "";

    if (/^https:\/\/wa\.me\//i.test(href)) {
      eventName = "click_whatsapp";
      contactMethod = "whatsapp";
    } else if (/^tel:/i.test(href)) {
      eventName = "click_phone";
      contactMethod = "phone";
    } else if (/^mailto:/i.test(href)) {
      eventName = "click_email";
      contactMethod = "email";
    } else if (/^https:\/\/(?:www\.)?google\.[^/]+\/maps/i.test(href)) {
      eventName = "click_maps";
      contactMethod = "maps";
    }

    if (!eventName) return;
    trackContact(eventName, contactMethod);
  });
})();
