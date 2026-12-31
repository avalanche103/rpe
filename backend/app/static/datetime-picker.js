(function () {
  const WEEKDAYS = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"];
  const MONTHS = [
    "январь", "февраль", "март", "апрель", "май", "июнь",
    "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь",
  ];

  function pad(value) {
    return String(value).padStart(2, "0");
  }

  function parseValue(value) {
    const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(value || "");
    if (!match) {
      const now = new Date();
      return {
        year: now.getFullYear(),
        month: now.getMonth(),
        day: now.getDate(),
        hour: now.getHours(),
        minute: now.getMinutes(),
      };
    }
    return {
      year: Number(match[1]),
      month: Number(match[2]) - 1,
      day: Number(match[3]),
      hour: Number(match[4]),
      minute: Number(match[5]),
    };
  }

  function formatValue(parts) {
    return `${parts.year}-${pad(parts.month + 1)}-${pad(parts.day)}T${pad(parts.hour)}:${pad(parts.minute)}`;
  }

  function formatLabel(parts) {
    return `${pad(parts.day)}.${pad(parts.month + 1)}.${parts.year} ${pad(parts.hour)}:${pad(parts.minute)}`;
  }

  function mondayIndex(date) {
    return (date.getDay() + 6) % 7;
  }

  function closeAll(except) {
    document.querySelectorAll(".dt-picker.is-open").forEach((picker) => {
      if (picker !== except) picker.classList.remove("is-open");
    });
  }

  function renderCalendar(picker, state) {
    const grid = picker.querySelector(".dt-grid");
    const title = picker.querySelector(".dt-month");
    title.textContent = `${MONTHS[state.viewMonth]} ${state.viewYear}`;
    grid.innerHTML = "";
    WEEKDAYS.forEach((name) => {
      const head = document.createElement("div");
      head.className = "dt-weekday";
      head.textContent = name;
      grid.appendChild(head);
    });
    const first = new Date(state.viewYear, state.viewMonth, 1);
    const startOffset = mondayIndex(first);
    const daysInMonth = new Date(state.viewYear, state.viewMonth + 1, 0).getDate();
    for (let i = 0; i < startOffset; i += 1) {
      const empty = document.createElement("div");
      empty.className = "dt-empty";
      grid.appendChild(empty);
    }
    for (let day = 1; day <= daysInMonth; day += 1) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "dt-day";
      button.textContent = String(day);
      if (state.year === state.viewYear && state.month === state.viewMonth && state.day === day) {
        button.classList.add("is-selected");
      }
      button.addEventListener("click", (event) => {
        event.stopPropagation();
        state.year = state.viewYear;
        state.month = state.viewMonth;
        state.day = day;
        sync(picker, state);
        renderCalendar(picker, state);
      });
      grid.appendChild(button);
    }
  }

  function sync(picker, state) {
    const input = picker.querySelector("input[type='hidden']");
    const display = picker.querySelector(".dt-display");
    const hour = picker.querySelector(".dt-hour");
    const minute = picker.querySelector(".dt-minute");
    input.value = formatValue(state);
    display.textContent = formatLabel(state);
    hour.value = String(state.hour);
    minute.value = String(state.minute);
  }

  function enhance(nativeInput) {
    if (nativeInput.dataset.enhanced === "1") return;
    nativeInput.dataset.enhanced = "1";
    const parts = parseValue(nativeInput.value);
    const state = {
      ...parts,
      viewYear: parts.year,
      viewMonth: parts.month,
    };

    const picker = document.createElement("div");
    picker.className = "dt-picker";
    nativeInput.parentNode.insertBefore(picker, nativeInput);

    const hidden = document.createElement("input");
    hidden.type = "hidden";
    hidden.name = nativeInput.name;
    hidden.required = nativeInput.required;
    hidden.value = nativeInput.value;
    picker.appendChild(hidden);

    const display = document.createElement("button");
    display.type = "button";
    display.className = "dt-display";
    picker.appendChild(display);

    const popup = document.createElement("div");
    popup.className = "dt-popup";
    popup.innerHTML = `
      <div class="dt-nav">
        <button type="button" class="dt-prev secondary">‹</button>
        <strong class="dt-month"></strong>
        <button type="button" class="dt-next secondary">›</button>
      </div>
      <div class="dt-grid"></div>
      <div class="dt-time">
        <label>Часы <select class="dt-hour"></select></label>
        <label>Минуты <select class="dt-minute"></select></label>
      </div>
    `;
    picker.appendChild(popup);

    const hour = popup.querySelector(".dt-hour");
    const minute = popup.querySelector(".dt-minute");
    for (let value = 0; value < 24; value += 1) {
      const option = document.createElement("option");
      option.value = String(value);
      option.textContent = pad(value);
      hour.appendChild(option);
    }
    for (let value = 0; value < 60; value += 1) {
      const option = document.createElement("option");
      option.value = String(value);
      option.textContent = pad(value);
      minute.appendChild(option);
    }

    nativeInput.remove();

    display.addEventListener("click", (event) => {
      event.preventDefault();
      const open = picker.classList.contains("is-open");
      closeAll();
      if (!open) picker.classList.add("is-open");
    });
    popup.querySelector(".dt-prev").addEventListener("click", (event) => {
      event.stopPropagation();
      state.viewMonth -= 1;
      if (state.viewMonth < 0) {
        state.viewMonth = 11;
        state.viewYear -= 1;
      }
      renderCalendar(picker, state);
    });
    popup.querySelector(".dt-next").addEventListener("click", (event) => {
      event.stopPropagation();
      state.viewMonth += 1;
      if (state.viewMonth > 11) {
        state.viewMonth = 0;
        state.viewYear += 1;
      }
      renderCalendar(picker, state);
    });
    hour.addEventListener("change", () => {
      state.hour = Number(hour.value);
      sync(picker, state);
    });
    minute.addEventListener("change", () => {
      state.minute = Number(minute.value);
      sync(picker, state);
    });

    sync(picker, state);
    renderCalendar(picker, state);
  }

  document.addEventListener("click", (event) => {
    if (!event.target.closest || !event.target.closest(".dt-picker")) closeAll();
  });

  document.querySelectorAll("input[type='datetime-local']").forEach(enhance);
})();
