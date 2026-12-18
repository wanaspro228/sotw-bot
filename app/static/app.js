(() => {
  "use strict";
  const tg = window.Telegram?.WebApp;
  tg?.ready(); tg?.expand(); tg?.MainButton?.hide();

  const KEYS = { cart: "sotw_cart_v1", favorites: "sotw_favorites_v1" };
  const $ = id => document.getElementById(id);
  const state = {
    products: [], categories: [], brands: [], category: "all", brandFilter: "all", query: "", cart: readMap(KEYS.cart),
    favorites: readSet(KEYS.favorites), tab: "home", submitting: false,
    profile: null, orders: [], promo: null,
  };
  function readMap(key) {
    try {
      const rows = JSON.parse(localStorage.getItem(key) || "[]");
      return new Map(Array.isArray(rows) ? rows.filter(x => Array.isArray(x) &&
        Number.isInteger(Number(x[0])) && Number.isInteger(Number(x[1])) && Number(x[1]) > 0)
        .map(([id, qty]) => [Number(id), Number(qty)]) : []);
    } catch { return new Map(); }
  }
  function readSet(key) {
    try { const rows = JSON.parse(localStorage.getItem(key) || "[]"); return new Set(Array.isArray(rows) ? rows.map(Number).filter(Number.isInteger) : []); }
    catch { return new Set(); }
  }
  function persist() {
    try {
      localStorage.setItem(KEYS.cart, JSON.stringify([...state.cart]));
      localStorage.setItem(KEYS.favorites, JSON.stringify([...state.favorites]));
    } catch (e) { console.warn("Storage unavailable", e); }
  }
  function money(v) { return `${(Number(v) || 0).toLocaleString("ru-RU")} ₽`; }
  function count() { return [...state.cart.values()].reduce((a,b) => a+b, 0); }
  function total() {
    return [...state.cart].reduce((sum,[id,qty]) => sum + (state.products.find(p=>p.id===id)?.price || 0)*qty,0);
  }
  function finalTotal() { return Math.max(0, total() - (state.promo ? Math.floor(total()*state.promo.discount_percent/100) : 0)); }
  function esc(v) {
    return String(v ?? "").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
  }
  function imageUrl(v) {
    if (!v) return "";
    try { const u=new URL(String(v),location.origin); return ["http:","https:"].includes(u.protocol)?u.href:""; }
    catch { return ""; }
  }
  function toast(message) {
    const el=$("toast"); if(!el)return;
    el.textContent=message; el.classList.add("show");
    clearTimeout(toast.timer); toast.timer=setTimeout(()=>el.classList.remove("show"),3000);
  }
  function authHeaders(json=false) {
    return { "Accept":"application/json", ...(json?{"Content-Type":"application/json"}:{}),
      "X-Telegram-Init-Data":tg?.initData || "" };
  }
  async function apiGet(path) {
    if(!tg?.initData) throw new Error("Откройте Mini App через Telegram");
    const r=await fetch(path,{headers:authHeaders(),cache:"no-store"});
    if(!r.ok) throw new Error(r.status===401?"Не удалось проверить Telegram. Перезапустите Mini App.":`Ошибка сервера: ${r.status}`);
    return r.json();
  }
  function visibleProducts() {
    return state.products.filter(p=>(state.category==="all"||p.category===state.category)&&
      (state.brandFilter==="all"||String(p.brand||"").toLowerCase()===state.brandFilter.toLowerCase())&&
      (state.tab!=="favorites"||state.favorites.has(p.id))&&
      `${p.name} ${p.brand||p.description||""}`.toLowerCase().includes(state.query.toLowerCase()));
  }
  function renderProducts() {
    const root=$("products"); if(!root)return;
    const products=visibleProducts();
    if($("productCount"))$("productCount").textContent=`${products.length} позиций`;
    root.innerHTML=products.length?products.map(p=>{
      const img=imageUrl(p.image_url),fav=state.favorites.has(p.id);
      return `<article class="product" data-product="${p.id}" tabindex="0" role="button" aria-label="Подробнее о ${esc(p.name)}"><div class="product-art">
        <button class="favorite ${fav?"on":""}" data-fav="${p.id}" type="button" aria-label="${fav?"Убрать из избранного":"В избранное"}"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M19.5 4.8c-2.2-2-5.8-1.3-7.5 1.1-1.7-2.4-5.3-3.1-7.5-1.1-2.6 2.4-1.2 6.4 1 8.6L12 20l6.5-6.6c2.2-2.2 3.6-6.2 1-8.6Z" fill="${fav?"currentColor":"none"}" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"/></svg></button>
        ${img?`<img src="${esc(img)}" alt="${esc(p.name)}" loading="lazy" decoding="async" onerror="this.remove()">`:'<span class="placeholder">SOTW</span>'}
        </div><div class="product-info"><div class="product-name">${esc(p.name)}</div>
        <div class="product-brand">${esc(p.brand||"Бренд не указан")}</div>
        <div class="product-category">${esc(p.category_name||p.category||"")}</div>
        <div class="product-buy-row"><div class="product-price">${money(p.price)}</div>
        <button class="add-btn" data-add="${p.id}" type="button" aria-label="В корзину">В корзину</button></div>
        </div></article>`;
    }).join(""):'<div class="empty">Здесь пока ничего нет</div>';
    updateBadge();
  }
  function openProductDetail(p) {
    const dialog=$("productDialog"),root=$("productDetailContent");if(!dialog||!root)return;
    const img=imageUrl(p.image_url);
    root.innerHTML=`<div class="detail-image">${img?`<img src="${esc(img)}" alt="${esc(p.name)}" onerror="this.remove()">`:'<span class="placeholder">SOTW</span>'}</div>
      <div class="detail-copy"><h2>${esc(p.name)}</h2><div class="detail-brand">${esc(p.brand||"Бренд не указан")}</div>
      <div class="detail-description"><div class="detail-description-title">Подробное описание</div>${esc(p.details||"Подробное описание пока не добавлено.")}</div>
      <div class="detail-bottom"><strong>${money(p.price)}</strong><button class="primary-btn" type="button" data-detail-add="${p.id}">В корзину</button></div></div>`;
    dialog.showModal();
  }
  function updateBadge() { if($("cartBadge"))$("cartBadge").textContent=count(); }
  function renderCategories() {
    const root=$("categoryNav"); if(!root)return;
    root.innerHTML = '<button class="category ' + (state.category==="all"?"active":"") + '" data-category="all">Все товары</button>' +
      state.categories.map(c => '<button class="category ' + (state.category===c.key?"active":"") + '" data-category="' + esc(c.key) + '">' + esc(c.name) + '</button>').join("");
    const select=$("categoryFilter"); if(select)select.value=state.category;
  }
  function renderSearchFilters() {
    const categorySelect=$("categoryFilter"), brandSelect=$("brandFilter");
    if(categorySelect)categorySelect.innerHTML='<option value="all">Все категории</option>'+state.categories.map(c=>`<option value="${esc(c.key)}">${esc(c.name)}</option>`).join("");
    if(brandSelect)brandSelect.innerHTML='<option value="all">Все бренды</option>'+state.brands.map(b=>`<option value="${esc(b.name)}">${esc(b.name)}</option>`).join("");
    if(categorySelect)categorySelect.value=state.category;
    if(brandSelect)brandSelect.value=state.brandFilter;
  }
  async function loadProducts() {
    try {
      const [r, cr, br]=await Promise.all([fetch("/api/products",{headers:{Accept:"application/json"},cache:"no-store"}),fetch("/api/categories",{headers:{Accept:"application/json"},cache:"no-store"}),fetch("/api/brands",{headers:{Accept:"application/json"},cache:"no-store"})]);
      if(!cr.ok)throw new Error("Categories HTTP "+cr.status);
      state.categories=await cr.json(); if(!Array.isArray(state.categories))state.categories=[]; renderCategories();
      if(br.ok){state.brands=await br.json();if(!Array.isArray(state.brands))state.brands=[];}
      renderSearchFilters();
      if(!r.ok)throw new Error(`HTTP ${r.status}`);
      const data=await r.json(); if(!Array.isArray(data))throw new Error("Invalid catalog");
      state.products=data.filter(p=>p&&Number.isInteger(Number(p.id))&&Number.isFinite(Number(p.price)))
        .map(p=>({...p,id:Number(p.id),price:Number(p.price)}));
      const ids=new Set(state.products.map(p=>p.id));
      for(const id of state.cart.keys())if(!ids.has(id))state.cart.delete(id);
      for(const id of state.favorites)if(!ids.has(id))state.favorites.delete(id);
      persist();renderProducts();renderCart();
    } catch(e) { console.error("Catalog load failed",e); if($("products"))$("products").innerHTML='<div class="empty">Не удалось загрузить каталог. Обновите страницу.</div>'; }
  }
  function renderCart() {
    const root=$("cartItems"); if(!root)return;
    const rows=[...state.cart].map(([id,qty])=>({product:state.products.find(p=>p.id===id),id,qty})).filter(x=>x.product);
    if($("cartSummaryCount"))$("cartSummaryCount").textContent=`${count()} шт.`;
    if(!rows.length) {
      root.innerHTML='<div class="cart-empty"><span class="cart-empty-icon">▱</span><b>Корзина пока пуста</b><p>Добавь товары из каталога — они появятся здесь.</p><button class="secondary-btn" data-back-shop type="button">Вернуться в каталог</button></div>';
      $("cartFooter")?.classList.add("hidden");
    } else {
      root.innerHTML=rows.map(({product:p,id,qty})=>{
        const img=imageUrl(p.image_url);
        return `<article class="cart-row">
          <div class="cart-thumb">${img?`<img src="${esc(img)}" alt="" onerror="this.remove()">`:'<span>SOTW</span>'}</div>
          <div class="cart-product-copy"><b>${esc(p.name)}</b><small>${money(p.price)} за шт.</small>
            <div class="quantity-control"><button data-qty-dec="${id}" aria-label="Уменьшить">−</button><strong>${qty}</strong><button data-qty-inc="${id}" aria-label="Увеличить">+</button></div>
          </div>
          <div class="cart-row-end"><b>${money(p.price*qty)}</b><button class="remove-item" data-remove="${id}" type="button">Убрать</button></div>
        </article>`;
      }).join("");
      $("cartSubtotal").textContent=money(total());
      const discount=state.promo?Math.floor(total()*state.promo.discount_percent/100):0;
      $("promoDiscountLine").classList.toggle("hidden",!state.promo);
      $("promoDiscount").textContent=state.promo?`−${money(discount)} (${state.promo.discount_percent}%)`:"";
      $("cartTotal").textContent=money(finalTotal()); $("cartFooter").classList.remove("hidden");
    }
    updateBadge();
  }
  async function loadProfile() {
    const card=$("profileCard"); if(!card)return;
    try {
      const p=await apiGet("/api/me");state.profile=p;
      const name=[p.first_name,p.last_name].filter(Boolean).join(" ")||"Пользователь Telegram";
      const avatar=imageUrl(p.photo_url);
      card.innerHTML=`${avatar?`<img class="profile-avatar" src="${esc(avatar)}" alt="Аватар Telegram" referrerpolicy="no-referrer">`:'<div class="profile-avatar profile-avatar-fallback">S</div>'}
        <div><div class="profile-name">${esc(name)}</div><div class="profile-username">${esc(p.username?"@"+p.username:"username не указан")}</div></div>`;
      $("profileOrderCount").textContent=p.orders_count??0;
      const toyCount=Number(p.competition_toys)||0;
      const toyCounter=$("profileTreeCount");
      if(toyCounter)toyCounter.textContent=toyCount;
      const tree=$("profileTree");
      if(tree){
        tree.style.setProperty("height","300px","important");
        tree.style.setProperty("min-height","300px","important");
        tree.querySelectorAll(".contest-ornament").forEach(node=>node.remove());
        tree.classList.toggle("has-star",toyCount>=10);
        const palette=["#ff4057","#ffd34e","#31c5ff","#ff8b32","#b58cff","#62df9a"];
        const ornamentSize=Math.max(3,Math.min(8,220/Math.sqrt(Math.max(toyCount,1))));
        for(let i=0;i<toyCount;i++){
          const ornament=document.createElement("b");
          ornament.className="contest-ornament";
          const y=64+((i*37)%170);
          const halfWidth=9+(y-64)*0.50;
          const x=Math.sin(i*2.399963)*halfWidth;
          ornament.style.left=`calc(50% + ${x.toFixed(1)}px)`;
          ornament.style.top=`${y}px`;
          ornament.style.width=ornamentSize+"px";
          ornament.style.height=ornamentSize+"px";
          ornament.style.background=palette[i%palette.length];
          ornament.style.setProperty("--ornament-delay",`${(i%7)*0.13}s`);
          tree.appendChild(ornament);
        }
      }
    } catch(e) { card.innerHTML=`<div class="empty">${esc(e.message)}</div>`; $("profileOrderCount").textContent="—"; if($("profileTreeCount"))$("profileTreeCount").textContent="—"; }
  }
  const statusLabels={pending:["Ожидает подтверждения","pending"],accepted:["Принят","accepted"],closed:["Успешно","closed"],rejected:["Отклонён","rejected"]};
  function renderOrders() {
    const root=$("ordersList");if(!root)return;
    if(!state.orders.length){root.innerHTML='<div class="empty">У вас пока нет заказов</div>';return;}
    root.innerHTML=state.orders.map(o=>{
      const [label,cls]=statusLabels[o.status]||["Неизвестен",""];
      const date=o.created_at?new Date(o.created_at).toLocaleString("ru-RU"):"";
      const items=(o.items||[]).map(i=>`• ${esc(i.name)} × ${Number(i.quantity)||0} — ${money((Number(i.price)||0)*(Number(i.quantity)||0))}`).join("<br>");
      return `<article class="order-card"><div class="order-top"><div><div class="order-number">Заказ #${o.id}</div><div class="order-date">${esc(date)}</div></div><span class="order-status status-${cls}">${label}</span></div>
        <div class="order-items">${items}</div><div class="order-date">🚚 Доставка: ${esc(o.delivery_date||"—")} · ${esc(o.delivery_window||"время уточняется")}</div>${o.reschedule_requested_date?'<div class="promo-error">Запрошен перенос на '+esc(o.reschedule_requested_date)+'</div>':''}${["pending","accepted"].includes(o.status)?'<div class="order-reschedule"><input type="date" data-reschedule-date="'+o.id+'" min="'+new Date().toISOString().slice(0,10)+'"><button type="button" data-reschedule="'+o.id+'">Запросить перенос</button></div>':''}<div class="order-total">Итого: ${money(o.total)}</div></article>`;
    }).join("");
  }
  async function loadOrders() {
    const root=$("ordersList");if(root)root.innerHTML='<div class="loading">Загружаем заказы...</div>';
    try{state.orders=await apiGet("/api/me/orders");renderOrders();}
    catch(e){if(root)root.innerHTML=`<div class="empty">${esc(e.message)}</div>`;}
  }
  function setTab(tab) {
    state.tab=tab;
    for(const [id,show] of [["homeView",["home","favorites"].includes(tab)],["cartView",tab==="cart"],["profileView",tab==="profile"],["ordersView",tab==="orders"]])
      $(id)?.classList.toggle("hidden",!show);
    document.querySelectorAll(".nav-item").forEach(el=>el.classList.toggle("selected",el.dataset.tab===tab));
    $("searchToggle")?.classList.toggle("hidden",!["home","favorites"].includes(tab));
    if(tab==="profile")loadProfile();if(tab==="orders")loadOrders();if(tab==="cart")renderCart();
    if(["home","favorites"].includes(tab))renderProducts();
  }
  function openCheckout() {
    if(!count())return toast("Корзина пуста");
    $("checkoutTotal").textContent=`К оплате при подтверждении: ${money(finalTotal())}`;
    const date=$('checkoutForm')?.elements.namedItem("delivery_time");
    if(date&&!date.min){const now=new Date();date.min=new Date(now.getTime()-now.getTimezoneOffset()*60000).toISOString().slice(0,10);}
    $("checkoutDialog")?.showModal();
  }

  $("products")?.addEventListener("click",e=>{
    const add=e.target.closest("[data-add]"),fav=e.target.closest("[data-fav]"),card=e.target.closest("[data-product]");
    if(add){const id=Number(add.dataset.add);if(!state.products.some(p=>p.id===id))return;
      const next=(state.cart.get(id)||0)+1;if(next>50)return toast("Максимум 50 единиц товара");
      state.cart.set(id,next);persist();renderProducts();toast("Добавлено в корзину");
    } else if(fav){const id=Number(fav.dataset.fav);state.favorites.has(id)?state.favorites.delete(id):state.favorites.add(id);persist();renderProducts();}
    else if(card){const product=state.products.find(p=>p.id===Number(card.dataset.product));if(product)openProductDetail(product);}
  });
  $("productDetailContent")?.addEventListener("click",e=>{
    const button=e.target.closest("[data-detail-add]");if(!button)return;
    const id=Number(button.dataset.detailAdd);if(!state.products.some(p=>p.id===id))return;
    const next=(state.cart.get(id)||0)+1;if(next>50)return toast("Максимум 50 единиц товара");
    state.cart.set(id,next);persist();renderProducts();renderCart();$("productDialog")?.close();toast("Добавлено в корзину");
  });
  $("closeProductDialog")?.addEventListener("click",()=>$("productDialog")?.close());
  $("productDialog")?.addEventListener("click",e=>{if(e.target===$("productDialog"))$("productDialog").close();});
  $("cartItems")?.addEventListener("click",e=>{
    if(e.target.closest("[data-back-shop]"))return setTab("home");
    const inc=e.target.closest("[data-qty-inc]"),dec=e.target.closest("[data-qty-dec]"),remove=e.target.closest("[data-remove]");
    if(inc){const id=Number(inc.dataset.qtyInc);const q=state.cart.get(id)||0;if(q<50)state.cart.set(id,q+1);}
    if(dec){const id=Number(dec.dataset.qtyDec);const q=(state.cart.get(id)||0)-1;if(q<=0)state.cart.delete(id);else state.cart.set(id,q);}
    if(remove)state.cart.delete(Number(remove.dataset.remove));
    persist();renderCart();
  });
  $("categoryNav")?.addEventListener("click",e=>{
    const btn=e.target.closest("[data-category]"); if(!btn)return;
    state.category=btn.dataset.category||"all";renderCategories();renderProducts();
  });
  $("searchToggle")?.addEventListener("click",()=>{
    $("searchWrap")?.classList.toggle("hidden");if(!$("searchWrap")?.classList.contains("hidden"))$("searchInput")?.focus();
  });
  $("searchInput")?.addEventListener("input",e=>{state.query=e.target.value||"";renderProducts();});
  $("categoryFilter")?.addEventListener("change",e=>{state.category=e.target.value||"all";renderCategories();renderProducts();});
  $("brandFilter")?.addEventListener("change",e=>{state.brandFilter=e.target.value||"all";renderProducts();});
  document.querySelectorAll(".nav-item").forEach(btn=>btn.addEventListener("click",()=>setTab(btn.dataset.tab)));
  document.querySelectorAll("[data-open-orders]").forEach(btn=>btn.addEventListener("click",()=>setTab("orders")));
  $("ordersList")?.addEventListener("click",async e=>{
    const button=e.target.closest("[data-reschedule]");
    if(!button)return;
    const id=button.dataset.reschedule;
    const input=$("ordersList").querySelector('[data-reschedule-date="'+id+'"]');
    const date=input?.value;
    if(!date)return toast("Выберите новую дату");
    button.disabled=true;
    try{
      const response=await fetch("/api/orders/"+encodeURIComponent(id)+"/reschedule",{method:"POST",headers:authHeaders(true),body:JSON.stringify({date})});
      const data=await response.json().catch(()=>({}));
      if(!response.ok)throw new Error(data.detail||"Не удалось отправить запрос");
      toast("Запрос на перенос отправлен администраторам");
      await loadOrders();
    }catch(error){toast(error.message||"Ошибка переноса");}
    finally{button.disabled=false;}
  });
  $("refreshOrders")?.addEventListener("click",loadOrders);
  $("openCheckout")?.addEventListener("click",openCheckout);
  $("applyPromo")?.addEventListener("click",async()=>{
    const code=$("promoInput")?.value.trim().toUpperCase(); if(!code)return toast("Введите промокод");
    const button=$("applyPromo");button.disabled=true;
    try {
      const response=await fetch("/api/promo/validate",{method:"POST",headers:authHeaders(true),body:JSON.stringify({code})});
      const data=await response.json().catch(()=>({}));if(!response.ok)throw new Error(data.detail||"Промокод не подошёл");
      state.promo=data;$("promoMessage").textContent=`Промокод применён: скидка ${data.discount_percent}%`;$("promoMessage").className="promo-success";renderCart();toast("Скидка применена");
    } catch(error) {state.promo=null;$("promoMessage").textContent=error.message;$("promoMessage").className="promo-error";renderCart();}
    finally {button.disabled=false;}
  });
  $("closeDialog")?.addEventListener("click",()=>$("checkoutDialog")?.close());
  $("checkoutDialog")?.addEventListener("click",e=>{if(e.target===$("checkoutDialog"))$("checkoutDialog").close();});

  $("checkoutForm")?.addEventListener("submit",async e=>{
    e.preventDefault();if(state.submitting)return;
    if(!tg?.initData)return toast("Откройте магазин через Telegram");
    const form=e.currentTarget;if(!form.reportValidity())return;
    const data=new FormData(form);
    const payload={
      customer_name:String(data.get("customer_name")||"").trim(),
      address:String(data.get("address")||"").trim(),
      contact:String(data.get("contact")||"").trim(),
      delivery_time:String(data.get("delivery_time")||"").trim(),
      promo_code:state.promo?.code || null,
      items:[...state.cart].map(([product_id,quantity])=>({product_id,quantity}))
    };
    if(!payload.items.length)return toast("Корзина пуста");
    const button=form.querySelector('button[type="submit"]');
    state.submitting=true;if(button){button.disabled=true;button.textContent="Отправляем заказ…";}
    try {
      const response=await fetch("/api/orders",{method:"POST",headers:authHeaders(true),body:JSON.stringify(payload)});
      const result=await response.json().catch(()=>({}));
      if(!response.ok)throw new Error(result.detail||`Сервер отклонил заказ: ${response.status}`);
      state.cart.clear();state.promo=null;if($("promoInput"))$("promoInput").value="";if($("promoMessage"))$("promoMessage").textContent="";persist();renderCart();form.reset();$("checkoutDialog")?.close();
      toast(result.notification_sent===false?`Заказ #${result.id} сохранён, но уведомление админам не отправлено. Сообщите поддержке.`:`Заказ #${result.id} отправлен! Ориентировочная доставка: ${result.delivery_window || "время уточняется"}.`);
      await loadOrders();if(state.tab==="profile")await loadProfile();
    } catch(error) {
      console.error("Order submission failed",error);
      toast(error.message||"Не удалось отправить заказ. Корзина сохранена.");
    } finally {
      state.submitting=false;if(button){button.disabled=false;button.textContent="Подтвердить заказ →";}
    }
  });
  loadProducts();
})();