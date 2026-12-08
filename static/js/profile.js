const GENRE_BUCKETS = {
  Action: 0,
  Adventure: 0,
  Animation: 0,
  Children: 0,
  Comedy: 0,
  Crime: 0,
  Documentary: 0,
  Drama: 0,
  Family: 0,
  Fantasy: 0,
  "Film-Noir": 0,
  Kids: 0,
  History: 0,
  Horror: 0,
  Musical: 0,
  Mystery: 0,
  News: 0,
  Reality: 0,
  Romance: 0,
  "Sci-Fi": 0,
  Soap: 0,
  Talk: 0,
  "TV Movie": 0,
  Thriller: 0,
  War: 0,
  Politics: 0,
  Western: 0,
};

const GENRE_MAPPINGS = {
  "Action & Adventure": ["Action", "Adventure"],
  "Sci-Fi & Fantasy": ["Sci-Fi", "Fantasy"],
  "War & Politics": ["War", "Politics"],
};

const MONTH_LABELS = [
  "Jan",
  "Feb",
  "Mar",
  "Apr",
  "May",
  "Jun",
  "Jul",
  "Aug",
  "Sep",
  "Oct",
  "Nov",
  "Dec",
];

const chartInstances = new Map();

function isCompactViewport() {
  return window.matchMedia("(max-width: 600px)").matches;
}

function chartHeight(desktopHeight, mobileHeight = 240) {
  return isCompactViewport() ? mobileHeight : desktopHeight;
}

function readCssToken(styles, name, fallback) {
  const value = styles.getPropertyValue(name).trim();
  return value || fallback;
}

function getChartTheme() {
  const isDark = document.documentElement.dataset.theme === "dark";
  const styles = getComputedStyle(document.body);
  return {
    isDark,
    tooltipTheme: isDark ? "dark" : "light",
    primary: readCssToken(styles, "--chart-primary", isDark ? "#7eb5c4" : "#6543a4"),
    secondary: readCssToken(styles, "--chart-secondary", isDark ? "#c4a96d" : "#21566d"),
    tertiary: readCssToken(styles, "--chart-tertiary", isDark ? "#7dbfa3" : "#196b60"),
    quaternary: readCssToken(styles, "--chart-quaternary", isDark ? "#b794f4" : "#8a4b18"),
    grid: readCssToken(styles, "--chart-grid", isDark ? "rgba(126, 181, 196, 0.14)" : "rgba(101, 67, 164, 0.14)"),
    label: readCssToken(styles, "--chart-label", isDark ? "#d0dde5" : "#403a48"),
    muted: readCssToken(styles, "--chart-muted", isDark ? "#a9bbc4" : "#68616f"),
    markerStroke: readCssToken(styles, "--chart-marker-stroke", isDark ? "#1a2634" : "#fdfcfe"),
    radarPolygon: readCssToken(styles, "--chart-radar-polygon", isDark ? "rgba(126, 181, 196, 0.24)" : "rgba(101, 67, 164, 0.22)"),
    radarAlt: readCssToken(styles, "--chart-radar-alt", isDark ? "rgba(126, 181, 196, 0.04)" : "rgba(101, 67, 164, 0.04)"),
    fontMono: readCssToken(styles, "--font-mono", '"Courier New", monospace'),
    fontBody: readCssToken(styles, "--font-body", '"Inter", system-ui, sans-serif'),
  };
}

function isTruthyFlag(value) {
  if (typeof value === "boolean") return value;
  if (typeof value === "number") return value === 1;
  if (typeof value === "string") {
    const lowered = value.trim().toLowerCase();
    return lowered === "1" || lowered === "true" || lowered === "yes";
  }
  return false;
}

function safeGenres(rawGenre) {
  if (!rawGenre || typeof rawGenre !== "string") return [];
  return rawGenre
    .split(",")
    .map((g) => g.trim())
    .filter(Boolean);
}

async function getJson(url) {
  const response = await fetch(url);
  if (!response.ok) {
    throw new Error(`Request failed (${response.status})`);
  }
  return response.json();
}

function destroyChart(selector) {
  const existing = chartInstances.get(selector);
  if (existing) {
    try {
      existing.destroy();
    } catch (_) {
      /* Ignore chart teardown errors if container was cleared. */
    }
    chartInstances.delete(selector);
  }
}

function renderChartEmpty(selector, title, message) {
  destroyChart(selector);
  const container = document.querySelector(selector);
  if (!container) return;
  container.textContent = "";
  const box = document.createElement("div");
  box.className = "profile-empty-state";
  box.setAttribute("role", "status");
  const heading = document.createElement("h3");
  heading.textContent = title;
  const copy = document.createElement("p");
  copy.textContent = message;
  box.append(heading, copy);
  container.appendChild(box);
}

function renderChart(selector, options) {
  const container = document.querySelector(selector);
  if (!container) return;
  destroyChart(selector);
  container.textContent = "";
  if (typeof window.ApexCharts !== "function") {
    renderChartEmpty(selector, "Charts unavailable", "Unable to load chart library right now.");
    return;
  }
  const chart = new window.ApexCharts(container, options);
  chartInstances.set(selector, chart);
  chart.render();
}

function extractAdvancedStats(movies) {
  const uniqueDirectors = new Set();
  const uniqueGenres = new Set();
  const tvByMonth = Array(12).fill(0);
  const movieByMonth = Array(12).fill(0);

  let rewatchCount = 0;
  let cinemaCount = 0;

  for (const movie of movies) {
    const director = (movie.director || "").toString().trim();
    if (director && director !== "Unknown") {
      uniqueDirectors.add(director);
    }

    for (const genre of safeGenres(movie.genre)) {
      if (GENRE_MAPPINGS[genre]) {
        for (const mappedGenre of GENRE_MAPPINGS[genre]) {
          uniqueGenres.add(mappedGenre);
        }
      } else {
        uniqueGenres.add(genre);
      }
    }

    if (isTruthyFlag(movie.rewatch)) rewatchCount += 1;
    if (isTruthyFlag(movie.cinema)) cinemaCount += 1;

    const watchedDate = new Date(movie.v_date);
    if (!Number.isNaN(watchedDate.getTime())) {
      const monthIndex = watchedDate.getMonth();
      if (isTruthyFlag(movie.tv_show)) {
        tvByMonth[monthIndex] += 1;
      } else {
        movieByMonth[monthIndex] += 1;
      }
    }
  }

  return {
    uniqueDirectors: uniqueDirectors.size,
    uniqueGenres: uniqueGenres.size,
    rewatchCount,
    cinemaCount,
    tvByMonth,
    movieByMonth,
  };
}

function buildLastThreeYearsSeries(movies) {
  const currentYear = new Date().getFullYear();
  const targetYears = [currentYear - 2, currentYear - 1, currentYear];
  const countsByYear = Object.fromEntries(
    targetYears.map((year) => [year, Array(12).fill(0)]),
  );

  for (const movie of movies) {
    const watchedDate = new Date(movie.v_date);
    if (Number.isNaN(watchedDate.getTime())) continue;

    const year = watchedDate.getFullYear();
    const month = watchedDate.getMonth();
    if (countsByYear[year]) {
      countsByYear[year][month] += 1;
    }
  }

  return targetYears.map((year) => ({
    name: String(year),
    data: countsByYear[year],
  }));
}

function normalizeRating(rawRating) {
  if (rawRating === null || rawRating === undefined || String(rawRating).trim() === "") {
    return null;
  }
  const parsed = Number(rawRating);
  if (!Number.isFinite(parsed)) return null;
  const scaled = parsed > 5 ? Math.ceil(parsed / 2) : parsed;
  return Math.max(1, Math.min(5, scaled));
}

function renderDecadesChart(decades, theme) {
  if (!decades.labels.length) {
    renderChartEmpty("#decades-chart", "No release years yet", "Log titles with release years to see your decade spread.");
    return;
  }
  const compact = isCompactViewport();
  renderChart("#decades-chart", {
    series: [{ name: "Titles", data: decades.values }],
    chart: {
      height: chartHeight(230, 200),
      type: "bar",
      background: "transparent",
      foreColor: theme.label,
      toolbar: { show: false },
      parentHeightOffset: 0,
    },
    plotOptions: {
      bar: {
        borderRadius: 3,
        columnWidth: compact ? "58%" : "44%",
        dataLabels: { position: "top" },
      },
    },
    colors: [theme.secondary],
    dataLabels: {
      enabled: true,
      offsetY: -18,
      style: {
        fontSize: "11px",
        fontFamily: theme.fontMono,
        fontWeight: 700,
        colors: [theme.label],
      },
      formatter: (val) => (val > 0 ? `${val}` : ""),
    },
    xaxis: {
      categories: decades.labels,
      labels: {
        style: {
          colors: theme.label,
          fontFamily: theme.fontMono,
          fontSize: "11px",
          fontWeight: 600,
        },
      },
      axisBorder: { show: false },
      axisTicks: { show: false },
    },
    yaxis: {
      tickAmount: 4,
      labels: {
        style: {
          colors: theme.muted,
          fontFamily: theme.fontMono,
          fontSize: "11px",
        },
      },
    },
    grid: {
      borderColor: theme.grid,
      strokeDashArray: 3,
      xaxis: { lines: { show: false } },
      yaxis: { lines: { show: true } },
    },
    tooltip: {
      theme: theme.tooltipTheme,
      y: { formatter: (val) => `${val} ${val === 1 ? "title" : "titles"}` },
    },
  });
}

function renderTopGenresBar(top6Keys, top6Values, top6Avgs, theme) {
  const maxVal = Math.max(...top6Values, 1);
  renderChart("#bar-chart", {
    series: [{ name: "Watched titles", data: top6Values }],
    chart: {
      height: chartHeight(250, 220),
      type: "bar",
      background: "transparent",
      foreColor: theme.label,
      toolbar: { show: false },
      parentHeightOffset: 0,
    },
    plotOptions: {
      bar: {
        horizontal: true,
        borderRadius: 3,
        barHeight: "56%",
        dataLabels: { position: "top" },
      },
    },
    colors: [theme.primary],
    dataLabels: {
      enabled: true,
      textAnchor: "start",
      offsetX: 12,
      style: {
        fontSize: "11px",
        fontFamily: theme.fontMono,
        fontWeight: 700,
        colors: [theme.label],
      },
      formatter: (val) => `${val}`,
    },
    xaxis: {
      categories: top6Keys,
      max: Math.ceil(maxVal * 1.15) + 2,
      labels: {
        style: {
          colors: theme.muted,
          fontFamily: theme.fontMono,
          fontSize: "11px",
        },
      },
      axisBorder: { show: false },
      axisTicks: { show: false },
    },
    yaxis: {
      labels: {
        style: {
          colors: theme.label,
          fontFamily: theme.fontMono,
          fontSize: "11px",
          fontWeight: 600,
        },
      },
    },
    grid: {
      borderColor: theme.grid,
      strokeDashArray: 3,
      yaxis: { lines: { show: false } },
      xaxis: { lines: { show: true } },
    },
    tooltip: {
      theme: theme.tooltipTheme,
      y: {
        formatter: (val, { dataPointIndex }) => {
          const avg = top6Avgs?.[dataPointIndex];
          const countLabel = `${val} ${val === 1 ? "title" : "titles"}`;
          return avg ? `${countLabel} · ${avg}/5 avg` : countLabel;
        },
      },
    },
  });
}

function renderMonthlyMoviesLine(monthValues, theme) {
  const compact = isCompactViewport();
  renderChart("#line-chart", {
    series: [{ name: "Monthly watched titles", data: monthValues }],
    chart: {
      height: chartHeight(270, 220),
      type: "area",
      background: "transparent",
      foreColor: theme.label,
      toolbar: { show: false },
      parentHeightOffset: 0,
    },
    colors: [theme.secondary],
    fill: {
      type: "gradient",
      gradient: {
        shadeIntensity: 1,
        opacityFrom: theme.isDark ? 0.34 : 0.24,
        opacityTo: 0.02,
        stops: [0, 95, 100],
      },
    },
    dataLabels: { enabled: false },
    stroke: {
      curve: "smooth",
      width: 2.5,
      colors: [theme.secondary],
    },
    markers: {
      size: 3,
      colors: [theme.secondary],
      strokeColors: theme.markerStroke,
      strokeWidth: 2,
      hover: { size: 6 },
    },
    grid: {
      borderColor: theme.grid,
      strokeDashArray: 3,
      xaxis: { lines: { show: false } },
      yaxis: { lines: { show: true } },
    },
    xaxis: {
      categories: MONTH_LABELS,
      labels: {
        rotate: compact ? -45 : 0,
        style: {
          colors: theme.muted,
          fontFamily: theme.fontMono,
          fontSize: "11px",
        },
      },
      axisBorder: { show: false },
      axisTicks: { show: false },
    },
    yaxis: {
      tickAmount: 4,
      min: 0,
      labels: {
        style: {
          colors: theme.muted,
          fontFamily: theme.fontMono,
          fontSize: "11px",
        },
      },
    },
    tooltip: {
      theme: theme.tooltipTheme,
      y: { formatter: (val) => `${val} titles` },
    },
  });
}

function renderGenresRadar(top10Keys, top10Values, theme) {
  const compact = isCompactViewport();
  renderChart("#radar-chart", {
    series: [{ name: "Watched titles", data: top10Values }],
    chart: {
      height: chartHeight(280, 215),
      type: "radar",
      background: "transparent",
      foreColor: theme.label,
      toolbar: { show: false },
      parentHeightOffset: 0,
    },
    colors: [theme.primary],
    markers: {
      size: 3,
      colors: [theme.primary],
      strokeColors: theme.markerStroke,
      strokeWidth: 2,
    },
    fill: { opacity: theme.isDark ? 0.25 : 0.18 },
    stroke: {
      width: 2,
      colors: [theme.primary],
    },
    xaxis: {
      categories: top10Keys,
      labels: {
        show: true,
        style: {
          colors: Array(top10Keys.length).fill(theme.label),
          fontSize: compact ? "9px" : "11px",
          fontFamily: theme.fontMono,
          fontWeight: 600,
        },
      },
    },
    yaxis: {
      show: false,
      labels: { show: false },
      tickAmount: 4,
    },
    plotOptions: {
      radar: {
        size: compact ? 66 : 100,
        polygons: {
          strokeColors: theme.radarPolygon,
          connectorColors: theme.radarPolygon,
          fill: {
            colors: ["transparent", theme.radarAlt],
          },
        },
      },
    },
    tooltip: {
      theme: theme.tooltipTheme,
      y: { formatter: (val) => `${val} titles` },
    },
  });
}

function renderTvVsMoviesChart(stats, theme) {
  const compact = isCompactViewport();
  renderChart("#tv-vs-movies-chart", {
    series: [
      { name: "Movies", data: stats.movieByMonth },
      { name: "TV Shows", data: stats.tvByMonth },
    ],
    chart: {
      type: "bar",
      height: chartHeight(270, 220),
      stacked: true,
      background: "transparent",
      foreColor: theme.label,
      toolbar: { show: false },
    },
    plotOptions: {
      bar: { borderRadius: 3 },
    },
    dataLabels: { enabled: false },
    stroke: {
      width: 1,
      colors: [theme.markerStroke],
    },
    colors: [theme.primary, theme.tertiary],
    xaxis: {
      categories: MONTH_LABELS,
      labels: {
        rotate: compact ? -45 : 0,
        style: {
          colors: theme.muted,
          fontFamily: theme.fontMono,
          fontSize: "11px",
        },
      },
      axisBorder: { show: false },
      axisTicks: { show: false },
    },
    yaxis: {
      labels: {
        style: {
          colors: theme.muted,
          fontFamily: theme.fontMono,
          fontSize: "11px",
        },
      },
    },
    grid: {
      borderColor: theme.grid,
      strokeDashArray: 3,
      yaxis: { lines: { show: true } },
      xaxis: { lines: { show: false } },
    },
    legend: {
      position: "top",
      horizontalAlign: "right",
      offsetY: -4,
      labels: { colors: theme.label },
      fontFamily: theme.fontMono,
      fontSize: "11px",
    },
    tooltip: {
      theme: theme.tooltipTheme,
    },
  });
}

function renderDiversityChart(stats, theme) {
  const maxVal = Math.max(stats.uniqueDirectors, stats.uniqueGenres, 1);
  renderChart("#diversity-chart", {
    series: [{ name: "Count", data: [stats.uniqueDirectors, stats.uniqueGenres] }],
    chart: {
      type: "bar",
      height: 128,
      background: "transparent",
      foreColor: theme.label,
      toolbar: { show: false },
      parentHeightOffset: 0,
    },
    plotOptions: {
      bar: {
        horizontal: true,
        borderRadius: 3,
        barHeight: "48%",
        distributed: true,
        dataLabels: { position: "top" },
      },
    },
    colors: [theme.secondary, theme.tertiary],
    dataLabels: {
      enabled: true,
      textAnchor: "start",
      offsetX: 12,
      style: {
        fontSize: "11px",
        fontFamily: theme.fontMono,
        fontWeight: 700,
        colors: [theme.label],
      },
      formatter: (val) => `${val}`,
    },
    xaxis: {
      categories: ["Unique Directors", "Unique Genres"],
      max: Math.ceil(maxVal * 1.15) + 2,
      labels: { show: false },
      axisBorder: { show: false },
      axisTicks: { show: false },
    },
    yaxis: {
      labels: {
        style: {
          colors: theme.label,
          fontFamily: theme.fontMono,
          fontSize: "11px",
          fontWeight: 600,
        },
      },
    },
    grid: { show: false },
    legend: { show: false },
    tooltip: {
      theme: theme.tooltipTheme,
      y: { formatter: (val) => `${val} total` },
    },
  });
}

function renderHabitCountsChart(stats, theme) {
  const maxVal = Math.max(stats.cinemaCount, stats.rewatchCount, 1);
  renderChart("#habit-counts-chart", {
    series: [{ name: "Count", data: [stats.cinemaCount, stats.rewatchCount] }],
    chart: {
      type: "bar",
      height: 128,
      background: "transparent",
      foreColor: theme.label,
      toolbar: { show: false },
      parentHeightOffset: 0,
    },
    plotOptions: {
      bar: {
        horizontal: true,
        borderRadius: 3,
        barHeight: "48%",
        distributed: true,
        dataLabels: { position: "top" },
      },
    },
    colors: [theme.quaternary, theme.primary],
    dataLabels: {
      enabled: true,
      textAnchor: "start",
      offsetX: 12,
      style: {
        fontSize: "11px",
        fontFamily: theme.fontMono,
        fontWeight: 700,
        colors: [theme.label],
      },
      formatter: (val) => `${val}`,
    },
    xaxis: {
      categories: ["Cinema Visits", "Rewatch Count"],
      max: Math.ceil(maxVal * 1.15) + 2,
      labels: { show: false },
      axisBorder: { show: false },
      axisTicks: { show: false },
    },
    yaxis: {
      labels: {
        style: {
          colors: theme.label,
          fontFamily: theme.fontMono,
          fontSize: "11px",
          fontWeight: 600,
        },
      },
    },
    grid: { show: false },
    legend: { show: false },
    tooltip: {
      theme: theme.tooltipTheme,
      y: { formatter: (val) => `${val} times` },
    },
  });
}

function renderLastThreeYearsMonthlyChart(yearlySeries, theme) {
  const compact = isCompactViewport();
  renderChart("#yearly-monthly-line-chart", {
    series: yearlySeries,
    chart: {
      height: chartHeight(270, 220),
      type: "line",
      background: "transparent",
      foreColor: theme.label,
      toolbar: { show: false },
      parentHeightOffset: 0,
    },
    stroke: {
      curve: "smooth",
      width: [2, 2.5, 3],
    },
    markers: {
      size: 3,
      strokeColors: theme.markerStroke,
      strokeWidth: 2,
      hover: { size: 6 },
    },
    colors: [theme.tertiary, theme.secondary, theme.primary],
    grid: {
      borderColor: theme.grid,
      strokeDashArray: 3,
      xaxis: { lines: { show: false } },
      yaxis: { lines: { show: true } },
    },
    xaxis: {
      categories: MONTH_LABELS,
      labels: {
        rotate: compact ? -45 : 0,
        style: {
          colors: theme.muted,
          fontFamily: theme.fontMono,
          fontSize: "11px",
        },
      },
      axisBorder: { show: false },
      axisTicks: { show: false },
    },
    yaxis: {
      min: 0,
      tickAmount: 4,
      labels: {
        style: {
          colors: theme.muted,
          fontFamily: theme.fontMono,
          fontSize: "11px",
        },
      },
    },
    legend: {
      position: "top",
      horizontalAlign: "right",
      offsetY: -4,
      labels: {
        colors: theme.label,
        useSeriesColors: false,
      },
      fontFamily: theme.fontMono,
      fontSize: "11px",
      markers: { radius: 12 },
    },
    tooltip: {
      theme: theme.tooltipTheme,
      shared: true,
      intersect: false,
      y: { formatter: (val) => `${val ?? 0} titles` },
    },
  });
}

function prepareProfileSeries(movies) {
  const genreCounts = { ...GENRE_BUCKETS };
  const genreRatingSums = {};
  const genreRatingCounts = {};
  const decadeBuckets = new Map();
  const monthCounts = Array(12).fill(0);
  const maxValidYear = new Date().getFullYear() + 2;

  for (const movie of movies) {
    const rating = normalizeRating(movie.rating);
    for (const genre of safeGenres(movie.genre)) {
      const targets = GENRE_MAPPINGS[genre] || [genre];
      for (const target of targets) {
        if (genreCounts[target] !== undefined) {
          genreCounts[target] += 1;
          if (rating !== null) {
            genreRatingSums[target] = (genreRatingSums[target] || 0) + rating;
            genreRatingCounts[target] = (genreRatingCounts[target] || 0) + 1;
          }
        }
      }
    }

    const pYear = Number.parseInt(String(movie.p_year || "").trim(), 10);
    if (Number.isFinite(pYear) && pYear >= 1888 && pYear <= maxValidYear) {
      const bucket = pYear < 1970 ? 1960 : Math.floor(pYear / 10) * 10;
      decadeBuckets.set(bucket, (decadeBuckets.get(bucket) || 0) + 1);
    }

    const date = new Date(movie.v_date);
    if (!Number.isNaN(date.getTime())) {
      monthCounts[date.getMonth()] += 1;
    }
  }

  const sortedGenres = Object.entries(genreCounts).sort(([, a], [, b]) => b - a);
  const top6 = sortedGenres.slice(0, 6);
  const top10 = sortedGenres.slice(0, 10);
  const top6Avgs = top6.map(([name]) => {
    const cnt = genreRatingCounts[name] || 0;
    return cnt ? (genreRatingSums[name] / cnt).toFixed(1) : null;
  });

  const sortedDecadeKeys = Array.from(decadeBuckets.keys()).sort((a, b) => a - b);
  const decades = {
    labels: sortedDecadeKeys.map((bucket) => (bucket === 1960 ? "Pre-70s" : `${bucket}s`)),
    values: sortedDecadeKeys.map((bucket) => decadeBuckets.get(bucket)),
  };

  return {
    isEmpty: movies.length === 0,
    decades,
    top6Keys: top6.map(([name]) => name),
    top6Values: top6.map(([, value]) => value),
    top6Avgs,
    top10Keys: top10.map(([name]) => name),
    top10Values: top10.map(([, value]) => value),
    monthCounts,
    advancedStats: extractAdvancedStats(movies),
    yearlySeries: buildLastThreeYearsSeries(movies),
  };
}

function main() {
  const pathParts = window.location.pathname.split("/").filter(Boolean);
  let username = "";
  if (pathParts[0] === "profile" && pathParts.length > 1) {
    username = decodeURIComponent(pathParts[1]);
  } else {
    username =
      document.getElementById("profile-username")?.textContent?.trim() ||
      document.getElementById("username")?.textContent?.trim() ||
      "";
  }
  const endpoint = username ? `/data/${encodeURIComponent(username)}` : "/data";

  let preparedData = null;
  let dataError = null;
  let genomeRendered = false;
  let habitsRendered = false;

  const dataPromise = getJson(endpoint)
    .then((rows) => {
      preparedData = prepareProfileSeries(Array.isArray(rows) ? rows : []);
    })
    .catch((err) => {
      console.error("Failed to load profile chart data:", err);
      dataError = err;
    });

  async function renderGenomeCharts(force = false) {
    if (genomeRendered && !force) {
      window.dispatchEvent(new Event("resize"));
      return;
    }
    await dataPromise;
    genomeRendered = true;
    const selectors = ["#decades-chart", "#radar-chart", "#bar-chart", "#diversity-chart"];
    if (dataError) {
      selectors.forEach((sel) =>
        renderChartEmpty(sel, "Unable to load chart data", "Refresh the page to try again."),
      );
      return;
    }
    if (!preparedData || preparedData.isEmpty) {
      selectors.forEach((sel) =>
        renderChartEmpty(sel, "No films logged yet", "Log watched titles to unlock genre and era analytics."),
      );
      return;
    }
    const theme = getChartTheme();
    requestAnimationFrame(() => {
      renderDecadesChart(preparedData.decades, theme);
      renderGenresRadar(preparedData.top10Keys, preparedData.top10Values, theme);
      renderTopGenresBar(preparedData.top6Keys, preparedData.top6Values, preparedData.top6Avgs, theme);
      renderDiversityChart(preparedData.advancedStats, theme);
      setTimeout(() => window.dispatchEvent(new Event("resize")), 50);
    });
  }

  async function renderHabitsCharts(force = false) {
    if (habitsRendered && !force) {
      window.dispatchEvent(new Event("resize"));
      return;
    }
    await dataPromise;
    habitsRendered = true;
    const selectors = [
      "#habit-counts-chart",
      "#tv-vs-movies-chart",
      "#line-chart",
      "#yearly-monthly-line-chart",
    ];
    if (dataError) {
      selectors.forEach((sel) =>
        renderChartEmpty(sel, "Unable to load chart data", "Refresh the page to try again."),
      );
      return;
    }
    if (!preparedData || preparedData.isEmpty) {
      selectors.forEach((sel) =>
        renderChartEmpty(sel, "No viewing history yet", "Watching cadence charts will appear once titles are logged."),
      );
      return;
    }
    const theme = getChartTheme();
    requestAnimationFrame(() => {
      renderHabitCountsChart(preparedData.advancedStats, theme);
      renderTvVsMoviesChart(preparedData.advancedStats, theme);
      renderMonthlyMoviesLine(preparedData.monthCounts, theme);
      renderLastThreeYearsMonthlyChart(preparedData.yearlySeries, theme);
      setTimeout(() => window.dispatchEvent(new Event("resize")), 50);
    });
  }

  // ───────── Accessible Tab Switcher (Click + Keyboard Arrows) ─────────
  const tabBtns = Array.from(document.querySelectorAll('.profile-tabs [role="tab"]'));
  const tabPanes = Array.from(document.querySelectorAll(".profile-tab-pane"));

  function activateTab(btn, moveFocus = false) {
    const targetTabId = btn.getAttribute("data-tab");

    tabBtns.forEach((b) => {
      const selected = b === btn;
      b.setAttribute("aria-selected", String(selected));
      b.tabIndex = selected ? 0 : -1;
    });

    tabPanes.forEach((pane) => {
      const active = pane.id === targetTabId;
      pane.classList.toggle("is-active", active);
      pane.hidden = !active;
    });

    if (moveFocus) btn.focus();

    if (targetTabId === "tab-genome") {
      renderGenomeCharts();
    } else if (targetTabId === "tab-habits") {
      renderHabitsCharts();
    }
  }

  tabBtns.forEach((btn, index) => {
    btn.addEventListener("click", () => activateTab(btn));
    btn.addEventListener("keydown", (event) => {
      let nextIndex = null;
      if (event.key === "ArrowRight") nextIndex = (index + 1) % tabBtns.length;
      else if (event.key === "ArrowLeft") nextIndex = (index - 1 + tabBtns.length) % tabBtns.length;
      else if (event.key === "Home") nextIndex = 0;
      else if (event.key === "End") nextIndex = tabBtns.length - 1;
      if (nextIndex !== null) {
        event.preventDefault();
        activateTab(tabBtns[nextIndex], true);
      }
    });
  });

  // ───────── Live Light/Dark Theme Re-theming for Charts ─────────
  let lastTheme = document.documentElement.dataset.theme;
  const themeObserver = new MutationObserver(() => {
    const nextTheme = document.documentElement.dataset.theme;
    if (nextTheme === lastTheme) return;
    lastTheme = nextTheme;
    if (genomeRendered) renderGenomeCharts(true);
    if (habitsRendered) renderHabitsCharts(true);
  });
  themeObserver.observe(document.documentElement, {
    attributes: true,
    attributeFilter: ["data-theme"],
  });

  // Render charts immediately if a chart tab starts active.
  const initialActive = document.querySelector(".profile-tab-pane.is-active");
  if (initialActive?.id === "tab-genome") renderGenomeCharts();
  else if (initialActive?.id === "tab-habits") renderHabitsCharts();
}

main();
