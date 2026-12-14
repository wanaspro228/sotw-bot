
(() => {
  "use strict";

  const tg = window.Telegram?.WebApp;

  tg?.ready();
  tg?.expand();

  const STORAGE_KEYS = {
    cart: "sotw_cart_v1",
    favorites: "sotw_favorites_v1",
  };

  const state = {
    products: [],
    category: "all",
    query: "",
    cart: loadMap(STORAGE_KEYS.cart),
    favorites: loadSet(STORAGE_KEYS.favorites),
    tab: "home",
    submitting: false,
  };

  const $ = (id) => document.getElementById(id);

  function loadMap(key) {
    try {
      const data = JSON.parse(localStorage.getItem(key) || "[]");
      if (!Array.isArray(data)) return new Map();

      return new Map(
        data
          .filter(
            ([id, quantity]) =>
              Number.isInteger(Number(id)) &&
              Number.isInteger(Number(quantity)) &&
              Number(quantity) > 0
          )
          .map(([id, quantity]) => [Number(id), Number(quantity)])
      );
    } catch {
      return new Map();
    }
  }

  function loadSet(key) {
    try {
      const data = JSON.parse(localStorage.getItem(key) || "[]");
      return new Set(
        Array.isArray(data)
          ? data.map(Number).filter(Number.isInteger)
          : []
      );
    } catch {
      return new Set();
    }
  }

  function saveState() {
    try {
      localStorage.setItem(
        STORAGE_KEYS.cart,
        JSON.stringify([...state.cart.entries()])
      );

      localStorage.setItem(
        STORAGE_KEYS.favorites,
        JSON.stringify([...state.favorites])
      );
    } catch (error) {
      console.warn("Не удалось сохранить состояние:", error);
    }
  }

  function money(value) {
    const number = Number(value) || 0;
    return `${number.toLocaleString("ru-RU")} ₽`;
  }

  function total() {
    return [...state.cart.entries()].reduce((sum, [id, quantity]) => {
      const product = state.products.find(
        (item) => Number(item.id) === Number(id)
      );

      return sum + (product ? Number(product.price) * quantity : 0);
    }, 0);
  }

  function count() {
    return [...state.cart.values()].reduce(
      (sum, quantity) => sum + quantity,
      0
    );
  }

  function escapeHtml(value) {
    return String(value ?? "").replace(/[&<>"']/g, (char) => ({
      "&": "&amp;",
      "<": "&lt;",
      ">": "&gt;",
      '"': "&quot;",
      "'": "&#39;",
    })[char]);
  }

  function safeImageUrl(value) {
    if (!value) return "";

    try {
      const url = new URL(String(value), window.location.origin);

      if (url.protocol !== "https:" && url.protocol !== "http:") {
        return "";
      }

      return url.href;
    } catch {
      return "";
    }
  }

  function toast(message) {
    const element = $("toast");
    if (!element) return;

    element.textContent = message;
    element.classList.add("show");

    window.setTimeout(() => {
      element.classList.remove("show");
    }, 2500);
  }

  function visibleProducts() {
    return state.products.filter((product) => {
      const matchesCategory =
        state.category === "all" ||
        product.category === state.category;

      const matchesFavorites =
        state.tab !== "favorites" ||
        state.favorites.has(Number(product.id));

      const searchText =
        `${product.name || ""} ${product.description || ""}`.toLowerCase();

      const matchesSearch = searchText.includes(
        state.query.toLowerCase()
      );

      return (
        matchesCategory &&
        matchesFavorites &&
        matchesSearch
      );
    });
  }

  function render() {
    const container = $("products");
    if (!container) return;

    const products = visibleProducts();

    if ($("productCount")) {
      $("productCount").textContent = `${products.length} товаров`;
    }

    if (products.length === 0) {
      container.innerHTML =
        '<div class="empty">Ничего не найдено</div>';
    } else {
      container.innerHTML = products.map((product) => {
        const id = Number(product.id);
        const isFavorite = state.favorites.has(id);
        const image = safeImageUrl(product.image_url);

        return `
          <article class="product">
            <div class="product-art">
              <button
                class="favorite ${isFavorite ? "on" : ""}"
                data-fav="${id}"
                aria-label="Избранное"
                type="button"
              >${isFavorite ? "♥" : "♡"}</button>

              ${
                image
                  ? `<img
                      src="${escapeHtml(image)}"
                      alt="${escapeHtml(product.name)}"
                      loading="lazy"
                      onerror="this.remove()"
                    >`
                  : '<span class="placeholder">SOTW</span>'
              }
            </div>

            <div class="product-info">
              <button
                class="add-btn"
                data-add="${id}"
                aria-label="Добавить в корзину"
                type="button"
              >+</button>

              <div class="product-price">
                ${money(product.price)}
              </div>

              <div class="product-name">
                ${escapeHtml(product.name)}
              </div>

              <div class="product-desc">
                ${escapeHtml(product.description || "")}
              </div>
            </div>
          </article>
        `;
      }).join("");
    }

    if ($("cartBadge")) {
      $("cartBadge").textContent = count();
    }

    updateMainButton();
  }

  async function loadProducts() {
    const container = $("products");

    try {
      const response = await fetch("/api/products", {
        method: "GET",
        headers: {
          Accept: "application/json",
        },
        cache: "no-store",
      });

      if (!response.ok) {
        throw new Error(`Ошибка API: ${response.status}`);
      }

      const products = await response.json();

      if (!Array.isArray(products)) {
        throw new Error("Неверный формат каталога");
      }

      state.products = products
        .filter((product) =>
          product &&
          Number.isInteger(Number(product.id)) &&
          Number.isFinite(Number(product.price))
        )
        .map((product) => ({
          ...product,
          id: Number(product.id),
          price: Number(product.price),
        }));

      // Удаляем из корзины товары, которых больше нет в каталоге.
      const availableIds = new Set(
        state.products.map((product) => product.id)
      );

      for (const id of state.cart.keys()) {
        if (!availableIds.has(id)) {
          state.cart.delete(id);
        }
      }

      for (const id of state.favorites) {
        if (!availableIds.has(id)) {
          state.favorites.delete(id);
        }
      }

      saveState();
      render();
    } catch (error) {
      console.error("Ошибка загрузки каталога:", error);

      if (container) {
        container.innerHTML = `
          <div class="empty">
            Не удалось загрузить каталог.
            Попробуйте обновить страницу.
          </div>
        `;
      }

      toast("Ошибка загрузки каталога");
    }
  }

  function updateMainButton() {
    if (!tg?.MainButton) return;

    if (count() > 0) {
      tg.MainButton.setText(
        `Оформить · ${money(total())}`
      );
      tg.MainButton.show();
    } else {
      tg.MainButton.hide();
    }
  }

  function openCheckout() {
    if (count() === 0) {
      toast("Корзина пуста");
      return;
    }

    if (!state.products.length) {
      toast("Каталог ещё не загружен");
      return;
    }

    const dialog = $("checkoutDialog");

    if (!dialog) {
      toast("Окно оформления не найдено");
      return;
    }

    if ($("checkoutTotal")) {
      $("checkoutTotal").textContent =
        `Итого: ${money(total())}`;
    }

    if (!dialog.open) {
      dialog.showModal();
    }
  }

  if (tg?.MainButton) {
    tg.MainButton.onClick(openCheckout);
  }

  // Добавление товаров и управление избранным.
  $("products")?.addEventListener("click", (event) => {
    const addButton = event.target.closest("[data-add]");
    const favoriteButton = event.target.closest("[data-fav]");

    if (addButton) {
      const id = Number(addButton.dataset.add);

      const product = state.products.find(
        (item) => item.id === id
      );

      if (!product) {
        toast("Товар не найден");
        return;
      }

      const quantity = (state.cart.get(id) || 0) + 1;

      if (quantity > 50) {
        toast("Максимум 50 единиц товара");
        return;
      }

      state.cart.set(id, quantity);

      saveState();
      render();
      toast("Добавлено в корзину");
      return;
    }

    if (favoriteButton) {
      const id = Number(favoriteButton.dataset.fav);

      if (state.favorites.has(id)) {
        state.favorites.delete(id);
      } else {
        state.favorites.add(id);
      }

      saveState();
      render();
    }
  });

  // Категории.
  document.querySelectorAll(".category").forEach((button) => {
    button.addEventListener("click", () => {
      state.category = button.dataset.category || "all";

      document.querySelectorAll(".category").forEach((item) => {
        item.classList.toggle("active", item === button);
      });

      render();
    });
  });

  // Поиск.
  $("searchToggle")?.addEventListener("click", () => {
    $("searchWrap")?.classList.toggle("hidden");

    if (!$("searchWrap")?.classList.contains("hidden")) {
      $("searchInput")?.focus();
    }
  });

  $("searchInput")?.addEventListener("input", (event) => {
    state.query = event.target.value || "";
    render();
  });

  // Нижняя навигация.
  document.querySelectorAll(".nav-item").forEach((button) => {
    button.addEventListener("click", () => {
      const tab = button.dataset.tab;

      if (tab === "cart") {
        openCheckout();
        return;
      }

      if (tab === "profile") {
        toast("Профиль доступен через Telegram");
        return;
      }

      state.tab = tab === "favorites" ? "favorites" : "home";

      document.querySelectorAll(".nav-item").forEach((item) => {
        item.classList.toggle("selected", item === button);
      });

      render();
    });
  });

  // Закрытие оформления.
  $("closeDialog")?.addEventListener("click", () => {
    $("checkoutDialog")?.close();
  });

  $("checkoutDialog")?.addEventListener("click", (event) => {
    if (event.target === $("checkoutDialog")) {
      $("checkoutDialog").close();
    }
  });

  // Отправка заказа боту.
  $("checkoutForm")?.addEventListener("submit", (event) => {
    event.preventDefault();

    if (state.submitting) return;

    if (!tg || typeof tg.sendData !== "function") {
      toast("Откройте каталог через Telegram");
      return;
    }

    if (!tg.initData) {
      toast("Не удалось получить данные Telegram");
      return;
    }

    const formElement = event.currentTarget;

    if (!formElement.reportValidity()) {
      return;
    }

    const form = new FormData(formElement);

    const items = [...state.cart.entries()]
      .map(([id, quantity]) => {
        const product = state.products.find(
          (item) => item.id === id
        );

        if (!product) return null;

        return {
          product_id: product.id,
          name: product.name,
          price: product.price,
          quantity,
        };
      })
      .filter(Boolean);

    if (items.length === 0) {
      toast("Корзина пуста");
      return;
    }

    const payload = {
      customer_name: String(
        form.get("customer_name") || ""
      ).trim(),

      address: String(
        form.get("address") || ""
      ).trim(),

      contact: String(
        form.get("contact") || ""
      ).trim(),

      delivery_time: String(
        form.get("delivery_time") || ""
      ).trim(),

      items,

      total: total(),
    };

    if (
      !payload.customer_name ||
      !payload.address ||
      !payload.contact ||
      !payload.delivery_time
    ) {
      toast("Заполните все поля");
      return;
    }

    try {
      state.submitting = true;

      const submitButton = formElement.querySelector(
        'button[type="submit"]'
      );

      if (submitButton) {
        submitButton.disabled = true;
        submitButton.textContent = "Отправка...";
      }

      // Telegram передаст данные боту через web_app_data.
      tg.sendData(JSON.stringify(payload));

      // sendData закрывает Mini App.
      // Состояние очищаем только после успешного вызова метода.
      state.cart.clear();
      saveState();

      updateMainButton();

      toast("Данные заказа переданы Telegram");
    } catch (error) {
      console.error("Ошибка отправки заказа:", error);

      state.submitting = false;

      const submitButton = formElement.querySelector(
        'button[type="submit"]'
      );

      if (submitButton) {
        submitButton.disabled = false;
        submitButton.textContent = "Отправить заказ";
      }

      toast("Не удалось отправить заказ");
    }
  });

  // Запуск.
  loadProducts();
})();
