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
    if (restoreFocus && wasOpen) menuButton.focus({ preventScroll: true });
  };

  if (menuButton && mobileMenu && header) {
    menuButton.addEventListener("click", () => {
      const shouldOpen = menuButton.getAttribute("aria-expanded") !== "true";
      menuButton.setAttribute("aria-expanded", String(shouldOpen));
      menuButton.setAttribute("aria-label", shouldOpen ? menuLabels.close : menuLabels.open);
      mobileMenu.hidden = !shouldOpen;
      header.classList.toggle("is-open", shouldOpen);
      document.body.classList.toggle("menu-open", shouldOpen);
      if (shouldOpen) mobileMenu.querySelector("a, button")?.focus();
    });

    mobileMenu.querySelectorAll("a").forEach((link) => {
      link.addEventListener("click", () => closeMenu(true));
    });
    document.addEventListener("click", (event) => {
      if (!mobileMenu.hidden && !mobileMenu.contains(event.target) && !menuButton.contains(event.target)) {
        closeMenu();
      }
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

  const heroBooking = document.querySelector(".home-v2 .hero [data-booking]");
  const mobileActions = document.querySelector(".mobile-actions");
  if (heroBooking && mobileActions && "IntersectionObserver" in window) {
    // Keep the direct links available if scripts or observers aren't supported.
    mobileActions.hidden = heroBooking.getBoundingClientRect().bottom > 0;
    new IntersectionObserver(([entry]) => {
      mobileActions.hidden = entry.isIntersecting || entry.boundingClientRect.top >= 0;
    }).observe(heroBooking);
  }

  const supportsDialog = typeof window.HTMLDialogElement?.prototype.showModal === "function";
  const plainClick = (event) => !event.defaultPrevented && !event.metaKey && !event.ctrlKey &&
    !event.shiftKey && !event.altKey && event.button === 0;
  const closeOnBackdrop = (event) => {
    if (event.target !== event.currentTarget) return;
    const { top, bottom, left, right } = event.target.getBoundingClientRect();
    if (event.clientX < left || event.clientX > right || event.clientY < top || event.clientY > bottom) {
      event.target.close();
    }
  };

  const onSwipe = (element, move) => {
    let start;
    element.addEventListener("touchstart", (event) => {
      start = event.touches.length === 1 ? event.touches[0] : null;
    }, { passive: true });
    element.addEventListener("touchend", (event) => {
      if (!start) return;
      const end = event.changedTouches[0];
      const dx = end.clientX - start.clientX;
      const dy = end.clientY - start.clientY;
      start = null;
      if (Math.abs(dx) > Math.max(45, Math.abs(dy) * 1.5)) move(dx < 0 ? 1 : -1);
    }, { passive: true });
  };

  const dialog = document.querySelector("[data-gallery-dialog]");
  const dialogImage = dialog?.querySelector("[data-dialog-image]");
  const dialogCaption = dialog?.querySelector("[data-dialog-caption]");
  const dialogClose = dialog?.querySelector("[data-dialog-close]");
  const galleryItems = [...document.querySelectorAll("[data-gallery-item]")].filter(item => item.querySelector("img"));
  const album = document.querySelector("[data-postcards]");
  const postcards = [...document.querySelectorAll("[data-postcard]")];
  let showPostcard;
  if (album && postcards.length >= 3) {
    const deck = album.querySelector(".postcard-deck");
    const controls = album.querySelector(".postcard-controls");
    const share = album.querySelector(".postcard-share");
    const [previous, counter, next] = controls.children;
    let current = 0;
    showPostcard = (index) => {
      current = (index + postcards.length) % postcards.length;
      const before = (current + postcards.length - 1) % postcards.length;
      const after = (current + 1) % postcards.length;
      postcards.forEach((card, i) => {
        card.tabIndex = i === current ? 0 : -1;
        if (i === current) card.dataset.side = "current";
        else if (i === before) card.dataset.side = "previous";
        else if (i === after) card.dataset.side = "next";
        else delete card.dataset.side;
      });
      counter.textContent = `${current + 1} / ${postcards.length}`;
      if (share) {
        const card = postcards[current];
        const slug = new URL(card.href).pathname.split("/").pop().replace(/\.webp$/, "");
        const text = `${card.dataset.message}\nhttps://pensiuneacodrut.com/${slug}`;
        share.href = "https://wa.me/?text=" + encodeURIComponent(text);
        share.hidden = false;
      }
    };
    const turn = (step) => showPostcard(current + step);
    previous.addEventListener("click", () => turn(-1));
    next.addEventListener("click", () => turn(1));
    deck.addEventListener("click", (event) => {
      const side = event.target.closest("[data-side]")?.dataset.side;
      if (!plainClick(event) || !side || side === "current") return;
      event.preventDefault();
      turn(side === "next" ? 1 : -1);
    }, true);
    album.addEventListener("keydown", (event) => {
      if (event.altKey || event.metaKey || event.ctrlKey) return;
      if (!["ArrowLeft", "ArrowRight"].includes(event.key)) return;
      event.preventDefault();
      turn(event.key === "ArrowRight" ? 1 : -1);
      if (deck.contains(event.target)) postcards[current].focus({ preventScroll: true });
    });
    onSwipe(deck, turn);
    showPostcard(0);
    controls.hidden = false;
    album.classList.add("is-ready");
  }

  if (supportsDialog && galleryItems.length && dialog && dialogImage && dialogCaption && dialogClose) {
    let items = galleryItems;
    let active = 0;
    let opener;
    const controls = document.createElement("div");
    controls.className = "gallery-controls";
    controls.innerHTML = `
      <button type="button" aria-label="${isEnglish ? "Previous photo" : "Fotografia precedentă"}">←</button>
      <span></span>
      <button type="button" aria-label="${isEnglish ? "Next photo" : "Fotografia următoare"}">→</button>`;
    const [previous, counter, next] = controls.children;
    if (galleryItems.length > 1) dialogCaption.after(controls);
    dialogCaption.setAttribute("aria-live", "polite");
    dialogClose.autofocus = true;

    const showPhoto = (index) => {
      active = (index + items.length) % items.length;
      const item = items[active];
      const image = item.querySelector("img");
      dialogImage.src = item.href || image.src;
      dialogImage.alt = image.alt;
      dialogCaption.textContent = item.dataset.caption || image.alt;
      counter.textContent = `${active + 1} / ${items.length}`;
    };
    const bindGallery = (group, triggers = group) => triggers.forEach((item) => {
      item.setAttribute("aria-haspopup", "dialog");
      item.addEventListener("click", (event) => {
        if (!plainClick(event)) return;
        event.preventDefault();
        items = group;
        opener = item;
        showPhoto(group.indexOf(item));
        dialog.showModal();
      });
    });
    // Keep room covers in the full tour, but open a shorter tour from each room.
    bindGallery(galleryItems, galleryItems.filter(item => !item.closest(".room-gallery")));
    document.querySelectorAll(".room-gallery").forEach(room => bindGallery([...room.querySelectorAll("a")]));
    bindGallery(postcards);
    previous.addEventListener("click", () => showPhoto(active - 1));
    next.addEventListener("click", () => showPhoto(active + 1));
    dialog.addEventListener("keydown", (event) => {
      if (event.altKey || event.metaKey || event.ctrlKey) return;
      if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
      event.preventDefault();
      showPhoto(active + (event.key === "ArrowRight" ? 1 : -1));
    });
    onSwipe(dialogImage, (step) => showPhoto(active + step));
    dialogClose.addEventListener("click", () => dialog.close());
    dialog.addEventListener("click", closeOnBackdrop);
    dialog.addEventListener("close", () => {
      dialogImage.removeAttribute("src");
      if (items === postcards && showPostcard) {
        showPostcard(active);
        opener = items[active];
      }
      opener?.focus({ preventScroll: true });
    });
  }

  document.querySelectorAll("[data-current-year]").forEach((node) => {
    node.textContent = String(new Date().getFullYear());
  });

  // Contact and guide events share the same consent check and omit the query and fragment.
  const sendAnalyticsEvent = (eventName, parameters, action) => {
    try {
      window.codrutAnalytics?.track(eventName, {
        page_path: window.location.pathname,
        page_language: document.documentElement.lang || "ro",
        ...parameters,
      }, action);
    } catch (error) {
      console.warn("Analytics event could not be recorded.", error);
    }
  };

  const trackContact = (eventName, contactMethod, action) => {
    sendAnalyticsEvent(eventName, { contact_method: contactMethod }, action);
  };

  const guideBody = document.querySelector(".guide-page:not(.privacy-page) .guide-body");
  const stayDestinations = new Map([
    ["/#camere", "rooms"],
    ["/tarife-cazare-moieciu", "rates"],
    ["/cazare-familii-moieciu", "family"],
    ["/cazare-moieciu-cu-ciubar", "hot_tub"],
    ["/inchiriere-integrala-pensiune-moieciu", "whole"],
  ]);

  // Only the canonical slug is public. Omit query parameters and fragments.
  const canonical = document.querySelector('link[rel="canonical"]')?.href || "";
  const route = canonical.match(/^https:\/\/pensiuneacodrut\.com\/([a-z0-9-]*)\/?$/)?.[1];
  const bookingRef = "(Ref: " + (route || "Acasă") + ")";
  document.querySelectorAll('a[href^="https://wa.me/"]').forEach(link => {
    const url = new URL(link.href);
    if (!/^\/\d+$/.test(url.pathname) || link.classList.contains("postcard-share")) return;
    const body = url.searchParams.get("text") || "";
    if (!body.endsWith(bookingRef)) {
      url.searchParams.set("text", body ? body + "\n" + bookingRef : bookingRef);
      link.href = url.href;
    }
  });

  const wholeMinimumNights = 2;
  const bookingCopy = isEnglish ? {
    title: "Check availability", intro: "Send your dates on WhatsApp. Your host will confirm availability and the total price.",
    close: "Close", arrival: "Check-in", departure: "Check-out", adults: "Adults", children: "Children",
    stay: "Accommodation", unsure: "I haven’t decided yet", double: "Double room", family: "Family room",
    whole: "Whole guesthouse", wholeNote: `Whole guesthouse bookings require at least ${wholeMinimumNights} ${wholeMinimumNights === 1 ? "night" : "nights"}.`,
    earliest: "Earliest check-out",
    hotTub: "I’m interested in the hot tub", submit: "Continue to WhatsApp",
    greeting: "Hello! I’d like to check availability at Pensiunea Codruț.",
    hotTubMessage: "Please also let me know the availability and price of the hot tub.",
  } : {
    title: "Verifică disponibilitatea", intro: "Trimite perioada pe WhatsApp. Gazda îți confirmă locurile și prețul total.",
    close: "Închide", arrival: "Sosire", departure: "Plecare", adults: "Adulți", children: "Copii",
    stay: "Tipul de cazare", unsure: "Încă nu m-am hotărât", double: "Cameră dublă", family: "Cameră de familie",
    whole: "Pensiunea întreagă", wholeNote: `Pentru pensiunea întreagă, sejurul minim este de ${wholeMinimumNights} ${wholeMinimumNights === 1 ? "noapte" : "nopți"}.`,
    earliest: "Prima zi posibilă pentru plecare",
    hotTub: "Mă interesează și ciubărul", submit: "Continuă pe WhatsApp",
    greeting: "Bună ziua! Aș dori să verific disponibilitatea la Pensiunea Codruț.",
    hotTubMessage: "Mă interesează și ciubărul. Îmi puteți spune dacă este disponibil și cât costă?",
  };

  const dateValue = (date) => [date.getFullYear(), date.getMonth() + 1, date.getDate()]
    .map(part => String(part).padStart(2, "0")).join("-");
  const dateFormatter = new Intl.DateTimeFormat(isEnglish ? "en-GB" : "ro-RO", {
    day: "numeric", month: "long", year: "numeric", timeZone: "UTC",
  });

  const afterNights = (first, nights) => {
    const date = new Date(`${first}T12:00:00`);
    date.setDate(date.getDate() + nights);
    return dateValue(date);
  };
  const setDateLimits = (arrival, departure, nights) => {
    arrival.min = dateValue(new Date());
    const first = arrival.value && !arrival.validity.rangeUnderflow ? arrival.value : arrival.min;
    departure.min = afterNights(first, nights);
  };

  const budget = document.querySelector("[data-budget]");
  if (budget) {
    const doubleRate = Number(document.getElementById("tarif-dubla")?.textContent) || 240;
    const familyRate = Number(document.getElementById("tarif-familie")?.textContent) || 320;
    const updateEstimate = () => {
      const plan = budget.querySelector("#party").selectedOptions[0].dataset;
      const nights = Number(budget.querySelector("#nights").value);
      const total = (plan.double * doubleRate + plan.family * familyRate) * nights;
      budget.querySelector("output span").textContent =
        `${plan.rooms} · ${nights} ${nights === 1 ? "noapte" : "nopți"}`;
      budget.querySelector("output strong").textContent = `De la ${total.toLocaleString("ro-RO")} ${total === 1 ? "leu" : "lei"}`;
    };
    budget.addEventListener("change", updateEstimate);
    updateEstimate();
    budget.hidden = false;
  }
  const quick = document.querySelector("[data-quick-booking]");
  const quickFields = quick ? [...quick.querySelectorAll("input, select")] : [];
  if (quick) {
    const arrival = quick.querySelector('[name="arrival"]');
    const departure = quick.querySelector('[name="departure"]');
    const refresh = () => setDateLimits(arrival, departure, 1);
    arrival.addEventListener("input", refresh);
    quick.addEventListener("focusin", refresh);
    refresh();
  }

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
            <label>${copy.departure}<input name="departure" type="date" required aria-describedby="booking-date-note"></label>
            <p id="booking-date-note" class="booking-hint" aria-live="polite"></p>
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
      const dateNote = bookingDialog.querySelector("#booking-date-note");
      const updateDeparture = () => {
        const nights = stay.value === "whole" ? wholeMinimumNights : 1;
        setDateLimits(arrival, departure, nights);
        wholeNote.hidden = stay.value !== "whole";
        dateNote.textContent = departure.validity.rangeUnderflow
          ? `${copy.earliest} · ${dateFormatter.format(new Date(departure.min))}` : "";
      };

      const suggestDeparture = () => {
        if (bookingOpener.hasAttribute("data-budget-request") && arrival.value && arrival.validity.valid) {
          departure.value = afterNights(arrival.value, Number(budget.querySelector("#nights").value));
        }
        updateDeparture();
      };
      arrival.addEventListener("input", suggestDeparture);
      departure.addEventListener("input", updateDeparture);
      stay.addEventListener("change", updateDeparture);
      bookingDialog.querySelector(".booking-close").addEventListener("click", () => bookingDialog.close());
      bookingDialog.addEventListener("click", closeOnBackdrop);
      bookingDialog.addEventListener("close", () => {
        for (const field of quickFields) {
          const input = form.elements[field.name];
          if (input.validity.valid || !input.value) field.value = input.value;
        }
        (bookingOpener?.getClientRects().length ? bookingOpener : menuButton)?.focus({ preventScroll: true });
      });

      form.addEventListener("submit", (event) => {
        event.preventDefault();
        updateDeparture();
        if (!form.reportValidity()) return;
        const values = new FormData(form);
        const message = [
          bookingOpener.hasAttribute("data-budget-request")
            ? "Bună ziua! Îmi puteți confirma prețul total și disponibilitatea pentru acest sejur?"
            : copy.greeting,
          `${copy.arrival}: ${dateFormatter.format(new Date(values.get("arrival")))}`,
          `${copy.departure}: ${dateFormatter.format(new Date(values.get("departure")))}`,
          `${copy.adults}: ${values.get("adults")} · ${copy.children}: ${values.get("children")}`,
          `${copy.stay}: ${stay.selectedOptions[0].textContent}`,
        ];
        if (values.has("hotTub")) message.push(copy.hotTubMessage);
        const destination = new URL(bookingOpener.href);
        message.push(bookingRef);
        destination.searchParams.set("text", message.join("\n"));
        trackContact("availability_form_complete", "whatsapp", event);
        window.location.assign(destination.href);
      });
      prepareBooking = (opener) => {
        for (const field of quickFields) {
          if (field.value || field.name !== "adults") form.elements[field.name].value = field.value;
        }
        if (opener.dataset.booking !== "unsure") stay.value = opener.dataset.booking;
        if (opener.hasAttribute("data-booking-hot-tub")) form.elements.hotTub.checked = true;
        if (opener.hasAttribute("data-budget-request")) {
          const plan = budget.querySelector("#party").selectedOptions[0].dataset;
          form.elements.adults.value = plan.adults;
          form.elements.children.value = plan.children;
          stay.querySelector('[value="combination"]')?.remove();
          if (Number(plan.double) + Number(plan.family) === 1) {
            stay.value = plan.family === "1" ? "family" : "double";
          } else {
            stay.add(new Option(plan.rooms, "combination"));
            stay.value = "combination";
          }
          suggestDeparture();
          return;
        }
        updateDeparture();
      };
    }
    bookingOpener = link;
    prepareBooking(link);
    bookingDialog.showModal();
    bookingDialog.scrollTop = 0;
    trackContact("availability_open", "whatsapp");
  };

  if (supportsDialog) {
    document.querySelectorAll("[data-booking]").forEach(link => link.setAttribute("aria-haspopup", "dialog"));
  }

  document.addEventListener("click", (event) => {
    if (!(event.target instanceof Element)) return;
    const link = event.target.closest("a[href]");
    if (!link || link.classList.contains("postcard-share")) return;

    if (supportsDialog && link.hasAttribute("data-booking") && plainClick(event)) {
      event.preventDefault();
      openBooking(link);
      return;
    }

    if (guideBody?.contains(link) && link.origin === window.location.origin) {
      const target = link.pathname === "/" ? "/" + link.hash : link.pathname;
      const destination = stayDestinations.get(target);
      if (destination) sendAnalyticsEvent("guide_to_stay", { stay_destination: destination });
      return;
    }

    const href = link.href;
    if (/^https:\/\/wa\.me\//i.test(href)) {
      trackContact("click_whatsapp", "whatsapp", event);
    } else if (/^tel:/i.test(href)) {
      trackContact("click_phone", "phone");
    } else if (/^mailto:/i.test(href)) {
      trackContact("click_email", "email");
    } else if (/^https:\/\/(?:www\.)?google\.(?:com|ro)\/maps(?:[/?#]|$)/i.test(href)) {
      const placeId = new URLSearchParams(link.search).get("query_place_id");
      if (link.hasAttribute("data-guesthouse-map") || placeId === "ChIJwTv00os3s0ARm7v3Bo26CHc") {
        trackContact("click_maps", "maps");
      }
      else sendAnalyticsEvent("guide_map_click");
    }
  });
})();
