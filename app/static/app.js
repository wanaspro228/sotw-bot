(() => {
  const tg = window.Telegram?.WebApp;
  tg?.ready();
  tg?.expand();

  const state = { products: [], category: "all", query: "", cart: new Map(), favorites: new Set(), tab: "home" };
  const $ = (id) => document.getElementById(id);
  const money = (n) => `${Number(n).toLocaleString("ru-RU")} ₽`;
  const total = () => [...state.cart.entries()].reduce((sum,[id,qty]) => {
    const p = state.products.find(x => x.id === id); return sum + (p ? p.price * qty : 0);
  }, 0);
  const count = () => [...state.cart.values()].reduce((a,b)=>a+b,0);

  function toast(message) {
    const el = $("toast"); el.textContent = message; el.classList.add("show");
    setTimeout(() => el.classList.remove("show"), 2300);
  }
  function visibleProducts() {
    return state.products.filter(p =>
      (state.category === "all" || p.category === state.category) &&
      (state.tab !== "favorites" || state.favorites.has(p.id)) &&
      `${p.name} ${p.description || ""}`.toLowerCase().includes(state.query.toLowerCase())
    );
  }
  function render() {
    const products = visibleProducts();
    $("productCount").textContent = `${products.length} товаров`;
    $("products").innerHTML = products.length ? products.map(p => `
      <article class="product">
        <div class="product-art">
          <button class="favorite ${state.favorites.has(p.id) ? "on" : ""}" data-fav="${p.id}" aria-label="В избранное">${state.favorites.has(p.id) ? "♥" : "♡"}</button>
          ${p.image_url ? `<img src="${escapeAttr(p.image_url)}" alt="${escapeAttr(p.name)}" loading="lazy" onerror="this.remove()">` : `<span class="placeholder">SOTW</span>`}
        </div>
        <div class="product-info">
          <button class="add-btn" data-add="${p.id}" aria-label="Добавить ${escapeAttr(p.name)}">+</button>
          <div class="product-price">${money(p.price)}</div>
          <div class="product-name">${escapeHtml(p.name)}</div>
          <div class="product-desc">${escapeHtml(p.description || "")}</div>
        </div>
      </article>`).join("") : `<div class="empty">Ничего не найдено</div>`;
    $("cartBadge").textContent = count();
    updateMainButton();
  }
  function escapeHtml(s) { return String(s).replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c])); }
  function escapeAttr(s) { return escapeHtml(s); }

  async function loadProducts() {
    try {
      const response = await fetch("/api/products");
      if (!response.ok) throw new Error("API error");
      state.products = await response.json();
      render();
    } catch (e) {
      $("products").innerHTML = '<div class="empty">Не удалось загрузить каталог. Попробуйте обновить страницу.</div>';
    }
  }
  function updateMainButton() {
    if (!tg?.MainButton) return;
    if (count() > 0) {
      tg.MainButton.setText(`Оформить · ${money(total())}`);
      tg.MainButton.show();
    } else tg.MainButton.hide();
  }
  function openCheckout() {
    if (!count()) return toast("Корзина пуста");
    $("checkoutTotal").textContent = `Итого: ${money(total())}`;
    $("checkoutDialog").showModal();
  }
  tg?.MainButton?.onClick(openCheckout);

  $("products").addEventListener("click", e => {
    const add = e.target.closest("[data-add]");
    const fav = e.target.closest("[data-fav]");
    if (add) {
      const id = Number(add.dataset.add);
      state.cart.set(id, (state.cart.get(id) || 0) + 1);
      render(); toast("Добавлено в корзину");
    }
    if (fav) {
      const id = Number(fav.dataset.fav);
      state.favorites.has(id) ? state.favorites.delete(id) : state.favorites.add(id);
      render();
    }
  });
  document.querySelectorAll(".category").forEach(btn => btn.addEventListener("click", () => {
    state.category = btn.dataset.category;
    document.querySelectorAll(".category").forEach(x => x.classList.toggle("active", x === btn));
    render();
  }));
  $("searchToggle").addEventListener("click", () => $("searchWrap").classList.toggle("hidden"));
  $("searchInput").addEventListener("input", e => { state.query = e.target.value; render(); });
  document.querySelectorAll(".nav-item").forEach(btn => btn.addEventListener("click", () => {
    const tab = btn.dataset.tab;
    if (tab === "cart") return openCheckout();
    if (tab === "profile") return toast("Профиль Telegram");
    state.tab = tab === "favorites" ? "favorites" : "home";
    document.querySelectorAll(".nav-item").forEach(x => x.classList.toggle("selected", x === btn));
    render();
  }));
  $("closeDialog").addEventListener("click", () => $("checkoutDialog").close());

  $("checkoutForm").addEventListener("submit", e => {
    e.preventDefault();
    if (!tg) return toast("Откройте каталог через Telegram");
    if (!tg.initData) return toast("Не удалось проверить сессию Telegram");
    const form = new FormData(e.currentTarget);
    const items = [...state.cart.entries()].map(([id, quantity]) => {
      const p = state.products.find(x => x.id === id);
      return p ? { product_id: p.id, name: p.name, price: p.price, quantity } : null;
    }).filter(Boolean);
    if (!items.length) return toast("Корзина пуста");
    const payload = {
      customer_name: String(form.get("customer_name")).trim(),
      address: String(form.get("address")).trim(),
      contact: String(form.get("contact")).trim(),
      delivery_time: String(form.get("delivery_time")).trim(),
      items,
      total: total()
    };
    tg.sendData(JSON.stringify(payload));
    state.cart.clear();
    render();
    $("checkoutDialog").close();
    toast("Заказ отправлен");
  });

  loadProducts();
})();
