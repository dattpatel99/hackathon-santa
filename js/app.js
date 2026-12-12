// Sleigh the Menu: talks to the Dinner Elf backend (see backend/README.md).
// Chat, HQ feed, menu card and status pill are all driven by GET /dinners/{id} plus the SSE stream /dinners/{id}/events.
(function () {
  var API = String(window.SLEIGH_API_BASE || "http://localhost:8000").replace(/\/+$/, "");
  var STORE_KEY = "sleigh.dinnerId";

  var managerThread = document.getElementById("manager-thread");
  var crewThread = document.getElementById("crew-thread");
  var managerForm = document.getElementById("manager-form");
  var managerInput = document.getElementById("manager-input");
  var statusLine = document.getElementById("status-line");
  var cartItems = document.getElementById("cart-items");
  var cartEmpty = document.getElementById("cart-empty");
  var cartNote = document.getElementById("cart-note");
  var cartTotal = document.getElementById("cart-total");

  var dinnerId = null;
  var source = null;
  var liveBubble = null; // Chef Santa bubble that is filling in from chat.token events
  var seen = {}; // message ids already on screen (SSE can replay after a reconnect)
  var locked = true; // only while the dinner loads (or the backend is unreachable); never during a run

  function money(value) {
    return "$" + Number(value).toFixed(2);
  }

  function setStatus(text) {
    statusLine.textContent = text;
  }

  function bubble(thread, who, text) {
    var item = document.createElement("li");
    item.className = "bubble " + who.toLowerCase().replace(/\s+/g, "-");
    var title = document.createElement("strong");
    title.textContent = who;
    var body = document.createElement("span");
    body.textContent = text;
    item.append(title, body);
    thread.appendChild(item);
    thread.scrollTop = thread.scrollHeight;
    return item;
  }

  function setLocked(active) {
    locked = active;
    managerInput.disabled = active;
    managerForm.querySelector("button").disabled = active;
    if (!active) managerInput.focus();
  }

  // The team works in the background; the input stays open so the host can keep talking to Chef Santa.
  function setWorking(active) {
    document.body.classList.toggle("working", active);
    managerInput.placeholder = active ? "Chef Santa is working. Keep chatting…" : "Emails, a time…";
  }

  function request(path, options) {
    return fetch(API + path, options).then(function (response) {
      if (response.ok) return response.json();
      return response
        .json()
        .catch(function () {
          return {};
        })
        .then(function (body) {
          var error = new Error(body.detail || "HTTP " + response.status);
          error.status = response.status;
          throw error;
        });
    });
  }

  // ---- rendering ----------------------------------------------------------------
  function addChat(message) {
    if (seen[message.id]) return;
    seen[message.id] = true;
    if (liveBubble && message.role === "assistant" && !message.quick) {  // quick = mid-run reply, the streaming bubble keeps going
      liveBubble.remove();
      liveBubble = null;
    }
    bubble(managerThread, message.author, message.text);
  }

  function addHq(message) {
    if (seen[message.id]) return;
    seen[message.id] = true;
    bubble(crewThread, message.bot_display, message.text);
  }

  function renderMenu(menu) {
    var title = document.getElementById("menu-title");
    var when = document.getElementById("menu-when");
    var guests = document.getElementById("menu-guests");
    var foot = document.getElementById("menu-foot");
    var complete = menu.courses.every(function (course) {
      return course.dish && course.cost != null;
    });

    if (menu.is_empty) {
      title.textContent = "The menu is blank";
      when.textContent = "Tell Chef Santa the emails and each course will appear.";
      guests.textContent = menu.title + " · " + menu.serve_time;
      foot.textContent = "The Chef has not plated anything yet.";
      foot.hidden = false;
    } else {
      title.textContent = menu.title;
      when.textContent = complete ? "Served at " + menu.serve_time : "Courses appear as the replies come in.";
      guests.textContent = menu.guests.length
        ? menu.guests.join(" · ")
        : menu.title + " · " + menu.serve_time;
      foot.textContent = "";
      foot.hidden = true;
    }

    menu.courses.forEach(function (course) {
      var slot = document.querySelector('.course-slot[data-course="' + course.course + '"]');
      if (!slot) return;
      var note = slot.querySelector("em");
      if (!course.dish) {
        slot.className = "course-slot waiting";
        slot.querySelector("strong").textContent = "Waiting on the emails";
        if (note) note.remove();
        return;
      }
      slot.className = "course-slot live";
      slot.querySelector("strong").textContent = course.dish;
      if (!note) {
        note = document.createElement("em");
        slot.appendChild(note);
      }
      var bits = [];
      if (course.minutes != null) bits.push(course.minutes + " min");
      if (course.cost != null) bits.push(money(course.cost));
      note.textContent = bits.join(" · ");
    });
  }

  function renderCart(cart) {
    var items = (cart && cart.items) || [];
    cartItems.innerHTML = "";
    cartEmpty.hidden = items.length > 0;
    cartTotal.hidden = items.length === 0;
    var note = "";
    items.forEach(function (item) {
      if (!note && item.note) note = item.note;
      var row = document.createElement("li");
      row.className = "cart-item";
      var main = document.createElement("div");
      var name = document.createElement("strong");
      name.textContent = item.item;
      var meta = document.createElement("span");
      meta.className = "cart-meta";
      meta.textContent = [item.quantity, item.store].filter(Boolean).join(" · ");
      main.append(name, meta);
      var price = document.createElement("span");
      price.className = "cart-price";
      price.textContent = money(item.price);
      var buy = document.createElement("a");
      buy.className = "button secondary buy";
      buy.textContent = "Buy";
      if (item.url) {
        buy.href = item.url;
        buy.target = "_blank";
        buy.rel = "noopener";
      } else {
        buy.className += " disabled";
      }
      row.append(main, price, buy);
      cartItems.appendChild(row);
    });
    cartNote.textContent = note;
    cartNote.hidden = !note;
    cartTotal.innerHTML = "";
    var label = document.createElement("span");
    label.textContent = "Cart total";
    var amount = document.createElement("span");
    amount.textContent = money((cart && cart.total) || 0);
    cartTotal.append(label, amount);
  }

  function applyState(state) {
    managerThread.innerHTML = "";
    crewThread.innerHTML = "";
    seen = {};
    liveBubble = null;
    state.chat.forEach(addChat);
    state.hq.forEach(addHq);
    renderMenu(state.menu);
    renderCart(state.cart);
    setStatus(state.status);
    setLocked(false);
    setWorking(Boolean(state.running));
  }

  // ---- live events ----------------------------------------------------------------
  function listen(type, handler) {
    source.addEventListener(type, function (event) {
      handler(JSON.parse(event.data));
    });
  }

  function connect(afterId) {
    if (source) source.close();
    source = new EventSource(API + "/dinners/" + dinnerId + "/events?after=" + afterId);
    listen("chat.token", function (data) {
      if (!liveBubble) liveBubble = bubble(managerThread, "Chef Santa", "");
      liveBubble.querySelector("span").textContent += data.text;
      managerThread.scrollTop = managerThread.scrollHeight;
    });
    listen("chat.message", addChat);
    listen("hq.message", addHq);
    listen("menu.updated", renderMenu);
    listen("cart.updated", renderCart);
    listen("status.updated", function (data) {
      setStatus(data.text);
    });
    listen("error", function (data) {
      bubble(managerThread, "Chef Santa", "Something went wrong in the kitchen: " + data.error);
    });
    listen("run.state", function (data) {
      setWorking(Boolean(data.running));
    });
    listen("done", function () {
      liveBubble = null;
      setWorking(false);
    });
  }

  // ---- startup / sending -----------------------------------------------------------
  function createDinner() {
    return request("/dinners", { method: "POST" });
  }

  function start() {
    var fresh = new URLSearchParams(window.location.search).has("new");
    var saved = fresh ? null : window.localStorage.getItem(STORE_KEY);
    var load = saved
      ? request("/dinners/" + saved).catch(function (error) {
          if (error.status === 404) return createDinner();
          throw error;
        })
      : createDinner();
    load
      .then(function (state) {
        dinnerId = state.id;
        window.localStorage.setItem(STORE_KEY, dinnerId);
        applyState(state);
        connect(state.last_event_id);
      })
      .catch(function () {
        bubble(managerThread, "Chef Santa", "I can't reach the kitchen at " + API + ". Start the backend (see backend/README.md) and reload.");
        setLocked(true);
      });
  }

  managerForm.addEventListener("submit", function (event) {
    event.preventDefault();
    var text = managerInput.value.trim();
    if (!text || locked || !dinnerId) return;
    managerInput.value = "";
    managerInput.focus();
    request("/dinners/" + dinnerId + "/messages", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ content: text }),
    }).catch(function (error) {
      bubble(managerThread, "Chef Santa", "I could not send that: " + error.message);
    });
  });

  setLocked(true); // locked until the dinner loads
  start();
})();
