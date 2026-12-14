(() => {
  "use strict";

  const tg = window.Telegram?.WebApp;
  tg?.ready();
  tg?.expand();

  const KEYS = { cart: "sotw_cart_v1", favorites: "sotw_favorites_v1" };
  const state = {
    products: [], category: "all", query: "",
    cart: readMap(KEYS.cart), favorites: readSet(KEYS.favorites),
    tab: "home", submitting: false,
  };
  const $ = (id) => document.getElementById(id);

  function readMap(key) {
    try {
      const rows = JSON.parse(localStorage.getItem(key) || "[]");
      if (!Array.isArray(rows)) return new Map();
      return new Map(rows.filter(row => Array.isArray(row) &&
        Number.isInteger(Number(row[0])) && Number.isInteger(Number(row[1])) &&
        Number(row[1]) > 0).map(([id, qty]) => [Number(id), Number(qty)]));
    } catch { return new Map(); }
  }
  function readSet(key) {
    try {
      const rows = JSON.parse(localStorage.getItem(key) || "[]");
      return new Set(Array.isArray(rows) ? rows.map(Number).filter(Number.isInteger) : []);
    } catch { return new Set(); }
  }
  function persist() {
    try {
      localStorage.setItem(KEYS.cart, JSON.stringify([...state.cart]));
      localStorage.setItem(KEYS.favorites, JSON.stringify([...state.favorites]));
    } catch (error) { console.warn("Local storage unavailable", error); }
  }
  function money(value) {
    return `${(Number(value) || 0).toLocaleString("ru-RU")} ₽`;
  }
  function total() {
    return [...state.cart].reduce((sum, [id, qty]) => {
      const product = state.products.find(p => p.id === id);
      return sum + (product ? product.price * qty : 0);
    }, 0);
  }
  function count() { return [...state.cart.values()].reduce((a, b) => a + b, 0); }
  function esc(value) {
    return String(value ?? "").replace(/[&<>"']/g, c => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
    })[c]);
  }
  function imageUrl(value) {
    if (!value) return "";
    try {
      const url = new URL(String(value), location.origin);
      return ["http:", "https:"].includes(url.protocol) ? url.href : "";
    } catch { return ""; }
  }
  function toast(message) {
    const el = $("toast");
    if (!el) return;
    el.textContent = message;
    el.classList.add("show");
    setTimeout(() => el.classList.remove("show"), 2400);
  }
  function visibleProducts() {
    return state.products.filter(p =>
      (state.category === "all" || p.category === state.category) &&
      (state.tab !== "favorites" || state.favorites.has(p.id)) &&
      `${p.name} ${p.description || ""}`.toLowerCase().includes(state.query.toLowerCase())
    );
  }
  function updateMainButton() {
    if (!tg?.MainButton) return;
    if (count()) {
      tg.MainButton.setText(`Оформить · ${money(total())}`);
      tg.MainButton.show();
    } else tg.MainButton.hide();
  }
  function render() {
    const root = $("products");
    if (!root) return;
    const products = visibleProducts();
    if ($("productCount")) $("productCount").textContent = `${products.length} товаров`;
    root.innerHTML = products.length ? products.map(p => {
      const img = imageUrl(p.image_url);
      const fav = state.favorites.has(p.id);
      return `<article class="product"><div class="product-art">
        <button class="favorite ${fav ? "on" : ""}" data-fav="${p.id}" type="button" aria-label="Избранное">${fav ? "♥" : "♡"}</button>
        ${img ? `<img src="${esc(img)}" alt="${esc(p.name)}" loading="lazy" onerror="this.remove()">` : `<span class="placeholder">SOTW</span>`}
        </div><div class="product-info"><button class="add-btn" data-add="${p.id}" type="button" aria-label="Добавить">+</button>
        <div class="product-price">${money(p.price)}</div><div class="product-name">${esc(p.name)}</div>
        <div class="product-desc">${esc(p.description || "")}</div></div></article>`;
    }).join("") : `<div class="empty">Ничего не найдено</div>`;
    if ($("cartBadge")) $("cartBadge").textContent = count();
    updateMainButton();
  }
  async function loadProducts() {
    try {
      const response = await fetch("/api/products", { headers: { Accept: "application/json" }, cache: "no-store" });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const data = await response.json();
      if (!Array.isArray(data)) throw new Error("Invalid catalog response");
      state.products = data.filter(p => p && Number.isInteger(Number(p.id)) && Number.isFinite(Number(p.price)))
        .map(p => ({ ...p, id: Number(p.id), price: Number(p.price) }));
      const ids = new Set(state.products.map(p => p.id));
      for (const id of state.cart.keys()) if (!ids.has(id)) state.cart.delete(id);
      for (const id of state.favorites) if (!ids.has(id)) state.favorites.delete(id);
      persist(); render();
    } catch (error) {
      console.error("Catalog loading failed", error);
      if ($("products")) $("products").innerHTML = '<div class="empty">Не удалось загрузить каталог. Обновите страницу.</div>';
      toast("Ошибка загрузки каталога");
    }
  }
  function openCheckout() {
    if (!count()) return toast("Корзина пуста");
    const dialog = $("checkoutDialog");
    if (!dialog) return toast("Окно оформления не найдено");
    if ($("checkoutTotal")) $("checkoutTotal").textContent = `Итого: ${money(total())}`;
    if (!dialog.open) dialog.showModal();
  }

  tg?.MainButton?.onClick(openCheckout);

  $("products")?.addEventListener("click", event => {
    const add = event.target.closest("[data-add]");
    const fav = event.target.closest("[data-fav]");
    if (add) {
      const id = Number(add.dataset.add);
      if (!state.products.some(p => p.id === id)) return toast("Товар не найден");
      const next = (state.cart.get(id) || 0) + 1;
      if (next > 50) return toast("Максимум 50 единиц товара");
      state.cart.set(id, next); persist(); render(); toast("Добавлено в корзину");
    } else if (fav) {
      const id = Number(fav.dataset.fav);
      state.favorites.has(id) ? state.favorites.delete(id) : state.favorites.add(id);
      persist(); render();
    }
  });

  document.querySelectorAll(".category").forEach(button => button.addEventListener("click", () => {
    state.category = button.dataset.category || "all";
    document.querySelectorAll(".category").forEach(el => el.classList.toggle("active", el === button));
    render();
  }));
  $("searchToggle")?.addEventListener("click", () => {
    $("searchWrap")?.classList.toggle("hidden");
    if (!$ ("searchWrap")?.classList.contains("hidden")) $("searchInput")?.focus();
  });
  $("searchInput")?.addEventListener("input", event => { state.query = event.target.value || ""; render(); });

  document.querySelectorAll(".nav-item").forEach(button => button.addEventListener("click", () => {
    const tab = button.dataset.tab;
    if (tab === "cart") return openCheckout();
    if (tab === "profile") return toast("Профиль доступен через Telegram");
    state.tab = tab === "favorites" ? "favorites" : "home";
    document.querySelectorAll(".nav-item").forEach(el => el.classList.toggle("selected", el === button));
    render();
  }));
  $("closeDialog")?.addEventListener("click", () => $("checkoutDialog")?.close());
  $("checkoutDialog")?.addEventListener("click", event => {
    if (event.target === $("checkoutDialog")) $("checkoutDialog").close();
  });

  $("checkoutForm")?.addEventListener("submit", event => {
    event.preventDefault();
    if (state.submitting) return;
    if (!tg || typeof tg.sendData !== "function" || !tg.initData) return toast("Откройте каталог через Telegram");
    const formEl = event.currentTarget;
    if (!formEl.reportValidity()) return;
    const form = new FormData(formEl);
    const items = [...state.cart].map(([product_id, quantity]) => ({ product_id, quantity }));
    if (!items.length) return toast("Корзина пуста");
    const payload = {
      customer_name: String(form.get("customer_name") || "").trim(),
      address: String(form.get("address") || "").trim(),
      contact: String(form.get("contact") || "").trim(),
      delivery_time: String(form.get("delivery_time") || "").trim(),
      items,
    };
    try {
      state.submitting = true;
      const button = formEl.querySelector('button[type="submit"]');
      if (button) { button.disabled = true; button.textContent = "Отправка..."; }
      tg.sendData(JSON.stringify(payload));
      // Do not claim server-side success here: Telegram closes the Mini App after sendData.
      // Cart is retained locally until the customer returns and can retry if needed.
    } catch (error) {
      console.error("sendData failed", error);
      state.submitting = false;
      const button = formEl.querySelector('button[type="submit"]');
      if (button) { button.disabled = false; button.textContent = "Отправить заказ"; }
      toast("Не удалось отправить заказ");
    }
  });

  loadProducts();
})();
