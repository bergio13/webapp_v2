document.addEventListener("DOMContentLoaded", function () {
  const form = document.getElementById("recommendation-form");
  const submitButton = document.getElementById("submit-button");
  const responseSection = document.getElementById("response-section");
  const formattedRecs = document.getElementById("formatted-recommendations");
  const responseMeta = document.getElementById("response-meta-text");
  const statusText = document.getElementById("status-text");
  const userRequestInput = document.getElementById("user_request");

  const movieDetailsCache = new Map();
  const cardTemplate = document.getElementById("discovery-card-template");
  // MEDIA TYPE SEGMENTED TOGGLE
  const segmentedBtns = document.querySelectorAll("#media-type-segmented .segmented-btn");
  const mediaTypeInput = document.getElementById("media_type_input");

  segmentedBtns.forEach(btn => {
    btn.addEventListener("click", function() {
      segmentedBtns.forEach(b => b.classList.remove("active"));
      this.classList.add("active");
      mediaTypeInput.value = this.dataset.value;
    });
  });

  document.getElementById("clear-prompt-btn").addEventListener("click", function() {
    userRequestInput.value = "";
  });

  // WATCHLIST AJAX ACTION
  async function handleWatchlistAdd(btn, title, year, director, mediaType) {
    btn.disabled = true;
    btn.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i> Saving...';

    try {
      const csrfToken = document.querySelector('input[name="csrf_token"]').value;
      const res = await fetch("/api/watchlist/add_ajax", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRFToken": csrfToken
        },
        body: JSON.stringify({ title, year, director, media_type: mediaType })
      });

      const data = await res.json();
      if (res.ok && data.success) {
        btn.classList.add("added");
        btn.innerHTML = '<i class="fa-solid fa-check"></i> In Watchlist';
      } else {
        btn.disabled = false;
        btn.innerHTML = '<i class="fa-solid fa-plus"></i> + Watchlist';
        alert(data.error || "Failed to add to watchlist.");
      }
    } catch (e) {
      btn.disabled = false;
      btn.innerHTML = '<i class="fa-solid fa-plus"></i> + Watchlist';
      alert("Error adding to watchlist.");
    }
  }

  // SINGLE CARD SWAP ACTION
  async function handleCardSwap(targetCard) {
    const activeTitles = Array.from(formattedRecs.querySelectorAll(".movie-frame[data-title]"),
      card => card.dataset.title);
    const rejectedTitle = targetCard.dataset.title;
    const formData = new FormData(form);
    const mediaType = mediaTypeInput.value;

    targetCard.style.opacity = "0.5";
    targetCard.style.pointerEvents = "none";

    try {
      const response = await fetch("/api/recommend_swap", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRFToken": formData.get("csrf_token")
        },
        body: JSON.stringify({
          user_request: userRequestInput.value,
          active_titles: activeTitles,
          rejected_title: rejectedTitle,
          media_type: mediaType,
          tone: formData.get("tone"),
          pace: formData.get("pace"),
          distance: formData.get("distance"),
          history_profile: formData.get("history_profile")
        })
      });

      if (!response.ok) throw new Error("Swap request failed");

      const items = parseStreamedText(await readRecommendations(response));
      if (!items.length) throw new Error("The stream contained no replacement card.");

      const card = await buildCard(items[0], mediaType);
      targetCard.replaceWith(card);
    } catch (err) {
      console.error(err);
      alert("Could not swap card at this time.");
    } finally {
      targetCard.style.opacity = "";
      targetCard.style.pointerEvents = "";
    }
  }

  // HELPER MOVIE DETAILS FETCH
  async function fetchMovieDetails(title, year, director) {
    const key = `${title.toLowerCase()}::${year}`;
    if (movieDetailsCache.has(key)) return movieDetailsCache.get(key);
    try {
      const params = new URLSearchParams({ title });
      if (year) params.set("year", String(year));
      if (director) params.set("director", String(director));
      const res = await fetch(`/api/movie_details?${params.toString()}`);
      if (res.ok) {
        const data = await res.json();
        movieDetailsCache.set(key, data);
        return data;
      }
    } catch (e) {}
    return null;
  }

  // PARSE STREAMED RECOMMENDATIONS
  function parseStreamedText(rawText) {
    const lines = (rawText || "").split("\n");
    const results = [];
    let current = null;

    for (const rawLine of lines) {
      const line = rawLine.trim();
      if (!line) continue;

      const numMatch = line.match(/^(?:###\s*)?(?:[1-4]\.|[-*])\s+\*?\*?(.+?)\*?\*?$/);
      if (numMatch) {
        const heading = numMatch[1].replace(/\*\*/g, "").trim();
        const hMatch = heading.match(/^(.*?)\s*\((?:c\.\s*)?(\d{4})\)\s*[-–—:]\s*(.*?)\s*$/) || heading.match(/^(.*?)\s*[-–—:]\s*(.*?)\s*$/);
        
        if (hMatch) {
          if (current && current.title) results.push(current);
          if (results.length >= 4) break;

          const part1 = hMatch[1] ? hMatch[1].trim() : "";
          const part2 = hMatch[2] ? hMatch[2].trim() : "";
          const part3 = hMatch[3] ? hMatch[3].trim() : "";

          current = {
            title: part1,
            year: /^\d{4}$/.test(part2) ? part2 : (/^\d{4}$/.test(part3) ? part3 : ""),
            director: part3 && !/^\d{4}$/.test(part3) ? part3 : (part2 && !/^\d{4}$/.test(part2) ? part2 : "Unknown Creator"),
            rating: "95/100",
            why: ""
          };
          continue;
        }
      }

      if (!current) continue;

      if (/^score\s*:/i.test(line)) {
        current.rating = line.slice(line.indexOf(":") + 1).replace(/\*\*/g, "").trim();
      } else if (/^comment\s*:/i.test(line) || /^rationale\s*:/i.test(line)) {
        current.why = line.slice(line.indexOf(":") + 1).replace(/\*\*/g, "").trim();
      } else if (!line.startsWith("**") && !line.startsWith("#")) {
        current.why = (current.why ? current.why + " " : "") + line.replace(/\*\*/g, "").trim();
      }
    }

    if (current && current.title && results.length < 4) {
      results.push(current);
    }
    return results.slice(0, 4);
  }

  // RENDER GALLERY CARDS
  async function buildCard(item, mediaType) {
    const details = await fetchMovieDetails(item.title, item.year, item.director);
    const fallbackPoster = "https://placehold.co/500x750/0f172a/7eb5c4?text=" +
      encodeURIComponent(item.title);
    const card = cardTemplate.content.firstElementChild.cloneNode(true);
    card.dataset.title = item.title;
    card.dataset.year = item.year;

    const poster = card.querySelector(".movie-poster");
    poster.alt = item.title;
    poster.addEventListener("error", () => { poster.src = fallbackPoster; }, { once: true });
    poster.src = details?.poster && !details.poster.includes("via.placeholder")
      ? details.poster : fallbackPoster;

    card.querySelector(".frame-title").textContent = item.title;
    card.querySelector(".frame-year").textContent = item.year;
    card.querySelector(".frame-director").textContent = item.director;
    card.querySelector(".frame-genre").textContent = details?.genre || "Cinematic Pick";
    card.querySelector(".frame-score").textContent = item.rating ? "Match " + item.rating : "95% Match";
    card.querySelector(".frame-rationale").textContent =
      item.why || "Perfect match for your current vibe profile.";

    const watchlistButton = card.querySelector(".card-watchlist");
    watchlistButton.addEventListener("click", event => {
      event.stopPropagation();
      handleWatchlistAdd(watchlistButton, item.title, item.year, item.director, mediaType);
    });

    const log = card.querySelector(".card-log");
    log.href = "/add_movie?" + new URLSearchParams({
      movie: item.title,
      p_year: item.year,
      director: item.director
    });
    log.addEventListener("click", event => event.stopPropagation());

    card.querySelector(".card-swap").addEventListener("click", event => {
      event.stopPropagation();
      handleCardSwap(card);
    });
    return card;
  }

  async function renderGalleryCards(items, mediaType) {
    const gallery = document.createElement("section");
    gallery.className = "movie-gallery";
    gallery.append(...await Promise.all(items.map(item => buildCard(item, mediaType))));
    formattedRecs.replaceChildren(gallery);
  }

  async function readRecommendations(response) {
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let text = "";

    try {
      while (true) {
        const { done, value } = await reader.read();
        if (done) return text;

        buffer += decoder.decode(value, { stream: true });
        const events = buffer.split("\n\n");
        buffer = events.pop();
        for (const event of events) {
          const payload = event.split("\n")
            .filter(line => line.startsWith("data: "))
            .map(line => line.slice(6))
            .join("\n");
          if (!payload) continue;

          let data;
          try {
            data = JSON.parse(payload);
          } catch {
            continue;
          }
          if (data.error) throw new Error(data.error);
          if (typeof data.token === "string") text += data.token;
        }
      }
    } catch (error) {
      await reader.cancel().catch(() => {});
      throw error;
    } finally {
      reader.releaseLock();
    }
  }

  // FORM SUBMISSION & SSE STREAMING
  if (form && submitButton) {
    form.addEventListener("submit", async function (e) {
      e.preventDefault();

      submitButton.classList.add("loading");
      submitButton.disabled = true;
      submitButton.textContent = "[ SYNTHESIZING RECOMMENDATIONS... ]";

      const activeCards = Array.from(formattedRecs.querySelectorAll(".movie-frame[data-title]"));
      const activeTitles = activeCards.map(c => c.dataset.title);

      const formData = new FormData(form);
      const requestPayload = {
        user_request: formData.get("user_request"),
        recommendation_mode: formData.get("recommendation_mode"),
        history_profile: formData.get("history_profile"),
        media_type: formData.get("media_type"),
        tone: formData.get("tone"),
        pace: formData.get("pace"),
        distance: formData.get("distance"),
        mood_preset: formData.get("mood_preset"),
        preferred_genres: formData.getAll("preferred_genres"),
        active_titles: activeTitles
      };

      const mediaTypeLabel = requestPayload.media_type === "tv" ? "TV Series" : (requestPayload.media_type === "movie" ? "Movies" : "Hybrid");

      responseMeta.textContent = `Format: ${mediaTypeLabel}`;

      responseSection.style.display = "block";
      statusText.textContent = "Synthesizing...";
      formattedRecs.innerHTML = `<p style="font-family:'VT323',monospace;font-size:1.2rem;color:var(--discover-cyan);">[ Neural engine synthesizing recommendations... ]</p>`;

      try {
        const response = await fetch("/api/recommend_stream", {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-CSRFToken": formData.get("csrf_token")
          },
          body: JSON.stringify(requestPayload)
        });

        if (!response.ok) {
          if (response.status === 429) {
            throw new Error("Rate limit reached: You can only request recommendations 5 times per hour. Please try again later.");
          }
          throw new Error("Failed to connect to recommendation server.");
        }

        const fullText = await readRecommendations(response);
        const items = parseStreamedText(fullText);

        if (!items || !items.length) {
          formattedRecs.innerHTML = `<div style="font-family:'VT323',monospace;font-size:1.2rem;color:var(--discover-gold);padding:1rem;background:rgba(20,25,35,0.8);border-radius:10px;border:1px solid rgba(255,200,100,0.3);">
            <p><strong>[ NEURAL STREAM NOTICE ]</strong> No structured card matches parsed from stream.</p>
            <details style="margin-top:0.5rem;font-size:0.95rem;color:var(--discover-muted);"><summary style="cursor:pointer;color:var(--discover-cyan);">View Raw LLM Output Stream</summary><pre style="white-space:pre-wrap;margin-top:0.5rem;color:var(--discover-light);"></pre></details>
          </div>`;
          formattedRecs.querySelector("pre").textContent = fullText || "(Empty response stream)";
        } else {
          await renderGalleryCards(items, requestPayload.media_type);
        }

        statusText.textContent = `Complete (${items.length} Synced)`;

      } catch (error) {
        console.error(error);
        statusText.textContent = "Error";
        const message = document.createElement("p");
        message.style.color = "var(--discover-gold)";
        message.textContent = error.message || "Could not load recommendations.";
        formattedRecs.replaceChildren(message);
      } finally {
        submitButton.classList.remove("loading");
        submitButton.disabled = false;
        submitButton.textContent = "[ LAUNCH NEURAL DISCOVERY ]";
      }
    });
  }
});
