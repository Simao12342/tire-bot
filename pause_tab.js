(function () {
  const FALLBACK_TIRES = [
    { pallet: "1", code: "40769150", size: "175/65R14", name: "Автошина 175/65R14 82T AOSEN DW02, зима" },
    { pallet: "2", code: "40769154", size: "205/55R16", name: "Автошина 205/55R16 91H AOSEN HW518, зима" },
    { pallet: "2", code: "40769157", size: "215/65R16", name: "Автошина 215/65R16 98T AOSEN HW518, зима" },
    { pallet: "2", code: "40714803", size: "185/65R14", name: "Автошина 185/65R14 86T TRIANGLE TR777, зима" },
    { pallet: "4", code: "40745374", size: "155/70R13", name: "Автошина 155/70R13 Estrada Samurai 75T, зима" },
    { pallet: "3", code: "40744723", size: "205/60R16", name: "Автошина 205/60R16 PREMIORRI Vimero-4Seasons 92H, літо" }
  ];

  const TIRE_CARDS = [
    { q: "Що означає індекс швидкості H на шині?", a: "Максимальна допустима швидкість до 210 км/год." },
    { q: "Як розшифрувати код DOT 3826 на боковині?", a: "Шина виготовлена на 38-му тижні 2026 року." },
    { q: "Чим маркування 3PMSF (сніжинка в горі) відрізняється від M+S?", a: "3PMSF підтверджує проходження сертифікованих тестів гальмування й тяги на снігу, тоді як M+S ставиться виробником за малюнком протектора." },
    { q: "Що означає цифра 55 у розмірі 205/55 R16?", a: "Висота профілю становить 55% від ширини шини 205 мм (≈ 112,75 мм)." },
    { q: "Для чого потрібне маркування XL (Extra Load)?", a: "Посилена конструкція каркаса, розрахована на підвищений індекс навантаження та вищий тиск." }
  ];

  let quizScore = Number(localStorage.getItem("tire_quiz_score") || 0);
  let cardIndex = 0;

  function initPauseTab() {
    if (document.getElementById("pause-section")) return;

    const section = document.createElement("div");
    section.id = "pause-section";
    section.innerHTML = `
      <div class="pause-subnav">
        <button class="pause-subbtn active" data-pane="pane-quiz">🎯 Артикули</button>
        <button class="pause-subbtn" data-pane="pane-2048">🛞 2048</button>
        <button class="pause-subbtn" data-pane="pane-snake">🐍 Змійка</button>
        <button class="pause-subbtn" data-pane="pane-relax">☕ Пауза</button>
      </div>

      <div id="pane-quiz" class="pause-pane">
        <div class="pause-card">
          <div class="pause-title">
            <span>Тренування складу</span>
            <span class="pause-badge">Бали: <b id="quiz-score-val">${quizScore}</b></span>
          </div>
          <div id="quiz-box"></div>
          <button class="pause-action-btn" id="quiz-next-btn">Наступне питання</button>
        </div>
      </div>

      <div id="pane-2048" class="pause-pane" style="display:none;">
        <div class="pause-card">
          <div class="pause-title">
            <span>Шинний 2048</span>
            <span class="pause-badge">Рекорд: <b id="best-2048">0</b></span>
          </div>
          <div style="font-size:13px;color:#475569;">Рахунок: <b id="score-2048">0</b> • Свайпай або тисни стрілки</div>
          <div class="grid-2048" id="grid-2048"></div>
          <button class="pause-action-btn secondary" id="reset-2048">Нова гра</button>
        </div>
      </div>

      <div id="pane-snake" class="pause-pane" style="display:none;">
        <div class="pause-card">
          <div class="pause-title">
            <span>Змійка на складі</span>
            <span class="pause-badge">Рекорд: <b id="best-snake">0</b></span>
          </div>
          <div style="font-size:13px;color:#475569;text-align:center;">Зібрано шин: <b id="score-snake">0</b></div>
          <canvas id="snake-canvas" width="280" height="280"></canvas>
          <div class="dpad-controls">
            <div></div>
            <button class="dpad-btn" data-dir="UP">⬆️</button>
            <div></div>
            <button class="dpad-btn" data-dir="LEFT">⬅️</button>
            <button class="dpad-btn" data-dir="DOWN">⬇️</button>
            <button class="dpad-btn" data-dir="RIGHT">➡️</button>
          </div>
          <button class="pause-action-btn" id="start-snake">Старт / Перезапуск</button>
        </div>
      </div>

      <div id="pane-relax" class="pause-pane" style="display:none;">
        <div class="pause-card">
          <div class="pause-title">
            <span>Шпаргалка маркувань</span>
            <span class="pause-badge" id="card-counter">1 / ${TIRE_CARDS.length}</span>
          </div>
          <div class="quiz-question" id="flashcard-q"></div>
          <div id="flashcard-a" style="display:none;font-size:14px;color:#15803d;background:#dcfce7;padding:10px;border-radius:10px;margin-bottom:8px;"></div>
          <div style="display:flex;gap:8px;">
            <button class="pause-action-btn secondary" id="flip-card-btn">Показати відповідь</button>
            <button class="pause-action-btn" id="next-card-btn">Далі ➡️</button>
          </div>
        </div>

        <div class="pause-card">
          <div class="pause-title">
            <span>Раунд-таймер (3 хв / 1 хв)</span>
            <span class="pause-badge" id="round-phase">Робота</span>
          </div>
          <div class="timer-display work" id="round-timer-display">03:00</div>
          <div style="display:flex;gap:8px;">
            <button class="pause-action-btn" id="round-toggle-btn">Старт</button>
            <button class="pause-action-btn secondary" id="round-reset-btn">Скинути</button>
          </div>
        </div>
      </div>
    `;

    document.body.appendChild(section);
    attachNavButton(section);
    bindSubnav(section);
    initQuiz();
    init2048();
    initSnake();
    initRelaxTools();
  }

  function attachNavButton(section) {
    const nav = document.querySelector("nav, .bottom-nav, .tab-bar, footer");
    if (nav) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "nav-item pause-nav-trigger";
      btn.style.cssText = "background:none;border:none;color:inherit;font:inherit;display:flex;flex-direction:column;align-items:center;justify-content:center;cursor:pointer;padding:4px 8px;";
      btn.innerHTML = `<span style="font-size:18px;">☕</span><span style="font-size:11px;">Пауза</span>`;
      btn.addEventListener("click", () => {
        document.querySelectorAll("main > div, .tab-content, .page, section").forEach(el => {
          if (el.id !== "pause-section" && !el.contains(nav)) el.style.display = "none";
        });
        section.classList.add("active");
        section.style.display = "block";
      });

      nav.querySelectorAll("button, a, .nav-item").forEach(other => {
        if (!other.classList.contains("pause-nav-trigger")) {
          other.addEventListener("click", () => {
            section.classList.remove("active");
            section.style.display = "none";
          });
        }
      });

      nav.appendChild(btn);
    } else {
      const floatBtn = document.createElement("button");
      floatBtn.textContent = "☕ Пауза";
      floatBtn.style.cssText = "position:fixed;bottom:72px;right:14px;z-index:999;background:#0f172a;color:#fff;border:none;border-radius:20px;padding:8px 14px;font-weight:600;box-shadow:0 4px 12px rgba(0,0,0,0.2);";
      floatBtn.onclick = () => {
        const isOpen = section.style.display === "block";
        section.style.display = isOpen ? "none" : "block";
      };
      document.body.appendChild(floatBtn);
    }
  }

  function bindSubnav(section) {
    section.querySelectorAll(".pause-subbtn").forEach(btn => {
      btn.addEventListener("click", () => {
        section.querySelectorAll(".pause-subbtn").forEach(b => b.classList.remove("active"));
        section.querySelectorAll(".pause-pane").forEach(p => (p.style.display = "none"));
        btn.classList.add("active");
        document.getElementById(btn.dataset.pane).style.display = "block";
      });
    });
  }

  function initQuiz() {
    const renderQuestion = () => {
      const source = (window.tiresData && window.tiresData.length >= 4) ? window.tiresData : FALLBACK_TIRES;
      const target = source[Math.floor(Math.random() * source.length)];
      const askPallet = Math.random() > 0.5 && target.pallet;

      const correct = askPallet ? String(target.pallet) : String(target.code);
      const pool = [...new Set(source.map(item => askPallet ? String(item.pallet) : String(item.code)).filter(v => v && v !== correct))];

      while (pool.length < 3) {
        pool.push(askPallet ? String(Math.floor(Math.random() * 15) + 1) : String(40700000 + Math.floor(Math.random() * 90000)));
      }

      const options = pool.sort(() => 0.5 - Math.random()).slice(0, 3).concat(correct).sort(() => 0.5 - Math.random());

      const box = document.getElementById("quiz-box");
      box.innerHTML = `
        <div class="quiz-question">
          ${askPallet
            ? `На якій палеті знаходиться:<br><b>${target.name}</b> (арт. ${target.code})?`
            : `Який артикул у позиції:<br><b>${target.name}</b> (${target.size})?`}
        </div>
        <div class="quiz-options">
          ${options.map(opt => `<button class="quiz-opt-btn" data-val="${opt}">${askPallet ? "Палета №" + opt : opt}</button>`).join("")}
        </div>
      `;

      let answered = false;
      box.querySelectorAll(".quiz-opt-btn").forEach(btn => {
        btn.addEventListener("click", () => {
          if (answered) return;
          answered = true;
          if (btn.dataset.val === correct) {
            btn.classList.add("correct");
            quizScore += 1;
            localStorage.setItem("tire_quiz_score", quizScore);
            document.getElementById("quiz-score-val").textContent = quizScore;
          } else {
            btn.classList.add("wrong");
            box.querySelectorAll(".quiz-opt-btn").forEach(b => {
              if (b.dataset.val === correct) b.classList.add("correct");
            });
          }
        });
      });
    };

    document.getElementById("quiz-next-btn").addEventListener("click", renderQuestion);
    renderQuestion();
  }

  function init2048() {
    let board = Array(16).fill(0);
    let score = 0;
    let best = Number(localStorage.getItem("tire_2048_best") || 0);
    document.getElementById("best-2048").textContent = best;

    const labels = {
      2: "R13", 4: "R14", 8: "R15", 16: "R16", 32: "R17",
      64: "R18", 128: "R19", 256: "R20", 512: "SUV", 1024: "XL", 2048: "PRO"
    };

    function spawn() {
      const empty = board.map((v, i) => (v === 0 ? i : -1)).filter(i => i !== -1);
      if (!empty.length) return;
      board[empty[Math.floor(Math.random() * empty.length)]] = Math.random() < 0.9 ? 2 : 4;
    }

    function render() {
      const grid = document.getElementById("grid-2048");
      grid.innerHTML = board.map(v => `
        <div class="cell-2048 ${v ? "c-" + v : ""}">
          ${v ? `<span>${v}</span><small>${labels[v] || ""}</small>` : ""}
        </div>
      `).join("");
      document.getElementById("score-2048").textContent = score;
      if (score > best) {
        best = score;
        localStorage.setItem("tire_2048_best", best);
        document.getElementById("best-2048").textContent = best;
      }
    }

    function slide(row) {
      let arr = row.filter(v => v);
      for (let i = 0; i < arr.length - 1; i++) {
        if (arr[i] === arr[i + 1]) {
          arr[i] *= 2;
          score += arr[i];
          arr[i + 1] = 0;
        }
      }
      arr = arr.filter(v => v);
      while (arr.length < 4) arr.push(0);
      return arr;
    }

    function move(dir) {
      const prev = board.join(",");
      for (let i = 0; i < 4; i++) {
        let line = [];
        for (let j = 0; j < 4; j++) {
          const idx = dir === "L" || dir === "R" ? i * 4 + j : j * 4 + i;
          line.push(board[idx]);
        }
        if (dir === "R" || dir === "D") line.reverse();
        line = slide(line);
        if (dir === "R" || dir === "D") line.reverse();
        for (let j = 0; j < 4; j++) {
          const idx = dir === "L" || dir === "R" ? i * 4 + j : j * 4 + i;
          board[idx] = line[j];
        }
      }
      if (prev !== board.join(",")) {
        spawn();
        render();
      }
    }

    function startNew() {
      board = Array(16).fill(0);
      score = 0;
      spawn();
      spawn();
      render();
    }

    const gridEl = document.getElementById("grid-2048");
    let sx = 0, sy = 0;
    gridEl.addEventListener("touchstart", e => {
      sx = e.touches[0].clientX;
      sy = e.touches[0].clientY;
    }, { passive: true });

    gridEl.addEventListener("touchend", e => {
      const dx = e.changedTouches[0].clientX - sx;
      const dy = e.changedTouches[0].clientY - sy;
      if (Math.max(Math.abs(dx), Math.abs(dy)) < 24) return;
      if (Math.abs(dx) > Math.abs(dy)) move(dx > 0 ? "R" : "L");
      else move(dy > 0 ? "D" : "U");
    });

    document.addEventListener("keydown", e => {
      if (document.getElementById("pane-2048").style.display === "none") return;
      if (e.key === "ArrowLeft") move("L");
      if (e.key === "ArrowRight") move("R");
      if (e.key === "ArrowUp") move("U");
      if (e.key === "ArrowDown") move("D");
    });

    document.getElementById("reset-2048").addEventListener("click", startNew);
    startNew();
  }

  function initSnake() {
    const canvas = document.getElementById("snake-canvas");
    const ctx = canvas.getContext("2d");
    const box = 14;
    const cells = canvas.width / box;
    let snake, dir, food, score, loop;
    let best = Number(localStorage.getItem("tire_snake_best") || 0);
    document.getElementById("best-snake").textContent = best;

    function spawnFood() {
      return {
        x: Math.floor(Math.random() * cells) * box,
        y: Math.floor(Math.random() * cells) * box
      };
    }

    function draw() {
      ctx.fillStyle = "#0f172a";
      ctx.fillRect(0, 0, canvas.width, canvas.height);

      ctx.fillStyle = "#facc15";
      ctx.beginPath();
      ctx.arc(food.x + box / 2, food.y + box / 2, box / 2.2, 0, Math.PI * 2);
      ctx.fill();

      snake.forEach((part, idx) => {
        ctx.fillStyle = idx === 0 ? "#38bdf8" : "#0284c7";
        ctx.fillRect(part.x + 1, part.y + 1, box - 2, box - 2);
      });

      let head = { x: snake[0].x, y: snake[0].y };
      if (dir === "LEFT") head.x -= box;
      if (dir === "RIGHT") head.x += box;
      if (dir === "UP") head.y -= box;
      if (dir === "DOWN") head.y += box;

      if (head.x < 0) head.x = canvas.width - box;
      if (head.x >= canvas.width) head.x = 0;
      if (head.y < 0) head.y = canvas.height - box;
      if (head.y >= canvas.height) head.y = 0;

      if (snake.some(s => s.x === head.x && s.y === head.y)) {
        clearInterval(loop);
        ctx.fillStyle = "rgba(15,23,42,0.75)";
        ctx.fillRect(0, 0, canvas.width, canvas.height);
        ctx.fillStyle = "#ffffff";
        ctx.font = "bold 18px sans-serif";
        ctx.textAlign = "center";
        ctx.fillText("Гру завершено! Рахунок: " + score, canvas.width / 2, canvas.height / 2);
        return;
      }

      snake.unshift(head);
      if (head.x === food.x && head.y === food.y) {
        score++;
        document.getElementById("score-snake").textContent = score;
        if (score > best) {
          best = score;
          localStorage.setItem("tire_snake_best", best);
          document.getElementById("best-snake").textContent = best;
        }
        food = spawnFood();
      } else {
        snake.pop();
      }
    }

    function startSnake() {
      clearInterval(loop);
      snake = [{ x: 7 * box, y: 7 * box }];
      dir = "RIGHT";
      score = 0;
      document.getElementById("score-snake").textContent = "0";
      food = spawnFood();
      loop = setInterval(draw, 145);
    }

    document.querySelectorAll(".dpad-btn").forEach(btn => {
      btn.addEventListener("click", () => {
        const d = btn.dataset.dir;
        if (d === "LEFT" && dir !== "RIGHT") dir = "LEFT";
        if (d === "RIGHT" && dir !== "LEFT") dir = "RIGHT";
        if (d === "UP" && dir !== "DOWN") dir = "UP";
        if (d === "DOWN" && dir !== "UP") dir = "DOWN";
      });
    });

    document.getElementById("start-snake").addEventListener("click", startSnake);
  }

  function initRelaxTools() {
    const renderCard = () => {
      const item = TIRE_CARDS[cardIndex];
      document.getElementById("card-counter").textContent = `${cardIndex + 1} / ${TIRE_CARDS.length}`;
      document.getElementById("flashcard-q").textContent = item.q;
      const ans = document.getElementById("flashcard-a");
      ans.textContent = item.a;
      ans.style.display = "none";
    };

    document.getElementById("flip-card-btn").addEventListener("click", () => {
      const ans = document.getElementById("flashcard-a");
      ans.style.display = ans.style.display === "none" ? "block" : "none";
    });

    document.getElementById("next-card-btn").addEventListener("click", () => {
      cardIndex = (cardIndex + 1) % TIRE_CARDS.length;
      renderCard();
    });
    renderCard();

    let secondsLeft = 180;
    let isWork = true;
    let timerId = null;

    function playGong() {
      try {
        const ctx = new (window.AudioContext || window.webkitAudioContext)();
        const osc = ctx.createOscillator();
        const gain = ctx.createGain();
        osc.type = "triangle";
        osc.frequency.setValueAtTime(520, ctx.currentTime);
        osc.frequency.exponentialRampToValueAtTime(180, ctx.currentTime + 0.7);
        gain.gain.setValueAtTime(0.3, ctx.currentTime);
        gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.75);
        osc.connect(gain);
        gain.connect(ctx.destination);
        osc.start();
        osc.stop(ctx.currentTime + 0.75);
      } catch (e) {}
    }

    function updateTimerUI() {
      const m = String(Math.floor(secondsLeft / 60)).padStart(2, "0");
      const s = String(secondsLeft % 60).padStart(2, "0");
      const disp = document.getElementById("round-timer-display");
      disp.textContent = `${m}:${s}`;
      disp.className = "timer-display " + (isWork ? "work" : "rest");
      document.getElementById("round-phase").textContent = isWork ? "Раунд (3 хв)" : "Перерва (1 хв)";
    }

    document.getElementById("round-toggle-btn").addEventListener("click", function () {
      if (timerId) {
        clearInterval(timerId);
        timerId = null;
        this.textContent = "Продовжити";
      } else {
        this.textContent = "Пауза";
        timerId = setInterval(() => {
          secondsLeft--;
          if (secondsLeft <= 0) {
            playGong();
            isWork = !isWork;
            secondsLeft = isWork ? 180 : 60;
          }
          updateTimerUI();
        }, 1000);
      }
    });

    document.getElementById("round-reset-btn").addEventListener("click", () => {
      clearInterval(timerId);
      timerId = null;
      isWork = true;
      secondsLeft = 180;
      document.getElementById("round-toggle-btn").textContent = "Старт";
      updateTimerUI();
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initPauseTab);
  } else {
    initPauseTab();
  }
})();
