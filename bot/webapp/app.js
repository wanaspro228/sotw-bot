const tg = window.Telegram.WebApp;
tg.expand();
tg.setHeaderColor('#0f0f0f');
tg.setBackgroundColor('#0f0f0f');

let products = [];
let cart = [];
let currentCat = 'all';

// Загрузка товаров
async function loadProducts() {
    try {
        const res = await fetch('/api/products');
        products = await res.json();
        renderProducts();
    } catch (e) {
        console.error(e);
    }
}

function renderProducts() {
    const grid = document.getElementById('productGrid');
    const search = document.getElementById('searchInput').value.toLowerCase();
    grid.innerHTML = '';

    const filtered = products.filter(p => {
        const matchCat = currentCat === 'all' || p.category === currentCat;
        const matchSearch = p.name.toLowerCase().includes(search);
        return matchCat && matchSearch;
    });

    filtered.forEach(p => {
        const card = document.createElement('div');
        card.className = 'card';
        card.innerHTML = `
            <div class="card-img">${p.photo_url ? `<img src="${p.photo_url}" style="width:100%;height:100%;object-fit:cover">` : '📷'}</div>
            <div class="card-body">
                <div class="card-title">${p.name}</div>
                <div class="card-desc">${p.description}</div>
                <div class="card-footer">
                    <div class="price">${p.price} ₽</div>
                    <button class="add-btn" onclick="addToCart(${p.id})">+</button>
                </div>
            </div>
        `;
        grid.appendChild(card);
    });
}

// Табы
document.querySelectorAll('.tab').forEach(tab => {
    tab.addEventListener('click', () => {
        document.querySelectorAll('.tab').forEach(t => t.classList.remove('active'));
        tab.classList.add('active');
        currentCat = tab.dataset.cat;
        renderProducts();
    });
});

document.getElementById('searchInput').addEventListener('input', renderProducts);

// Корзина
function addToCart(id) {
    const prod = products.find(p => p.id === id);
    const existing = cart.find(i => i.id === id);
    if (existing) {
        existing.qty++;
    } else {
        cart.push({ ...prod, qty: 1 });
    }
    updateMainButton();
    tg.HapticFeedback.impactOccurred('light');
}

function updateMainButton() {
    const total = cart.reduce((s, i) => s + i.price * i.qty, 0);
    if (cart.length > 0) {
        tg.MainButton.setText(`Оформить заказ (${total} ₽)`);
        tg.MainButton.show();
        tg.MainButton.onClick(() => openCheckout());
    } else {
        tg.MainButton.hide();
    }
}

// Чекаут
function openCheckout() {
    const modal = document.getElementById('checkoutModal');
    const summary = document.getElementById('cartSummary');
    const total = cart.reduce((s, i) => s + i.price * i.qty, 0);
    
    summary.innerHTML = cart.map(i => `${i.name} x${i.qty}`).join('<br>') + `<br><br><b>Итого: ${total} ₽</b>`;
    
    modal.classList.add('open');
    tg.BackButton.show();
    tg.BackButton.onClick(() => closeCheckout());
    tg.MainButton.hide();
}

function closeCheckout() {
    document.getElementById('checkoutModal').classList.remove('open');
    tg.BackButton.hide();
    updateMainButton();
}

function submitOrder() {
    const addr = document.getElementById('addr').value;
    const contact = document.getElementById('contact').value;
    const time = document.getElementById('time').value;

    if (!addr || !contact || !time) {
        tg.showAlert('Заполните все поля!');
        return;
    }

    const total = cart.reduce((s, i) => s + i.price * i.qty, 0);
    const data = {
        items: cart.map(i => ({ name: i.name, qty: i.qty, price: i.price })),
        total, address: addr, contact, time
    };

    tg.sendData(JSON.stringify(data));
}

// Старт
loadProducts();
