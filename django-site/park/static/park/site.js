const areas = document.querySelector("[data-areas]");
if (areas) {
    const tabs = Array.from(areas.querySelectorAll(".tabs a"));
    const panels = Array.from(areas.querySelectorAll(".panel"));
    let active = 0;

    function activate(index, updateHash) {
        active = index;
        tabs.forEach((tab, position) => {
            tab.setAttribute("aria-current", position === index ? "true" : "false");
            panels[position].hidden = position !== index;
        });
        tabs[index].scrollIntoView({block: "nearest", inline: "nearest"});
        if (updateHash) history.replaceState(null, "", tabs[index].hash);
    }

    function selectHash() {
        const index = tabs.findIndex(tab => tab.hash === location.hash);
        activate(Math.max(0, index), false);
    }

    tabs.forEach((tab, index) => tab.addEventListener("click", event => {
        event.preventDefault();
        activate(index, true);
    }));
    window.addEventListener("hashchange", selectHash);
    panels.forEach(panel => {
        let origin;
        panel.addEventListener("touchstart", event => {
            origin = event.touches.length === 1 ? event.touches[0] : null;
        }, {passive: true});
        panel.addEventListener("touchend", event => {
            if (!origin) return;
            const point = event.changedTouches[0];
            const deltaX = point.clientX - origin.clientX;
            const deltaY = point.clientY - origin.clientY;
            origin = null;
            if (Math.abs(deltaX) < 55 || Math.abs(deltaX) < 1.5 * Math.abs(deltaY)) return;
            const next = active + Math.sign(deltaX);
            if (next >= 0 && next < panels.length) activate(next, true);
        }, {passive: true});

        const selector = panel.querySelector("[data-history]");
        if (selector) {
            const observations = panel.querySelectorAll("[data-observation]");
            const selectDate = () => observations.forEach(item => {
                item.hidden = item.dataset.observation !== selector.value;
            });
            selector.closest("label").hidden = false;
            selector.addEventListener("change", selectDate);
            selectDate();
        }
    });
    selectHash();
}

function bindPhotoPreview(container) {
    const imagePreview = container.querySelector("[data-upload-preview]");
    if (!imagePreview) return;
    const saved = container.querySelector("[data-saved-photo]");
    const inputs = Array.from(container.querySelectorAll("input[type=file]"));
    let url;
    inputs.forEach(input => input.addEventListener("change", () => {
        if (url) URL.revokeObjectURL(url);
        if (input.files[0]) {
            inputs.filter(other => other !== input).forEach(other => { other.value = ""; });
            url = URL.createObjectURL(input.files[0]);
            imagePreview.src = url;
        }
        imagePreview.hidden = !input.files[0];
        if (saved) saved.hidden = !imagePreview.hidden;
    }));
}

const survey = document.querySelector("[data-survey]");
if (survey) {
    const list = survey.querySelector("[data-area-list]");
    const template = survey.querySelector("[data-empty-area]");
    const total = survey.elements["areas-TOTAL_FORMS"];
    const add = survey.querySelector("[data-add-area]");
    const previous = new Map(Array.from(survey.querySelectorAll("[data-previous]"), item => [
        item.dataset.previous, item.content,
    ]));
    const fields = () => Array.from(list.querySelectorAll("[data-area-form]"));
    const selectArea = row => row.querySelector('select[name$="-area"]');
    const remove = row => row.querySelector('input[name$="-DELETE"]');
    const updateOptions = () => {
        const active = fields().filter(row => !remove(row).checked);
        const used = new Set(active.map(row => selectArea(row).value));
        active.forEach(row => {
            const select = selectArea(row);
            Array.from(select.options).forEach(option => {
                option.disabled = Boolean(option.value && option.value !== select.value && used.has(option.value));
            });
        });
        add.disabled = active.length >= 11;
    };
    const bindArea = row => {
        bindPhotoPreview(row);
        const select = selectArea(row);
        const title = row.querySelector("[data-area-title]");
        const history = row.querySelector("[data-previous-report]");
        const update = () => {
            title.textContent = select.value ? select.selectedOptions[0].textContent : "אזור חדש";
            const content = previous.get(select.value);
            history.replaceChildren(...(content ? [content.cloneNode(true)] : []));
            updateOptions();
        };
        select.addEventListener("change", update);
        remove(row).addEventListener("change", updateOptions);
        update();
    };
    fields().forEach(bindArea);
    add.hidden = false;
    updateOptions();
    function addArea() {
        const index = Number(total.value);
        list.insertAdjacentHTML("beforeend", template.innerHTML.replaceAll("__prefix__", index));
        total.value = index + 1;
        const row = list.lastElementChild;
        bindArea(row);
        return row;
    }
    add.addEventListener("click", () => selectArea(addArea()).focus());
    enableDraftRecovery(survey, addArea, total);
    setInterval(() => {
        if (document.visibilityState === "visible") {
            fetch(survey.dataset.pingUrl, {cache: "no-store"}).catch(() => {});
        }
    }, 5 * 60 * 1000);
} else {
    bindPhotoPreview(document);
}

function enableDraftRecovery(form, addArea, total) {
    const status = form.querySelector("[data-save-status]");
    const submit = form.querySelector('button[type="submit"]');
    const restore = form.querySelector("[data-restore-draft]");
    const key = form.dataset.draftKey;
    const database = new Promise((resolve, reject) => {
        const request = indexedDB.open("bpark-drafts", 1);
        request.onupgradeneeded = () => request.result.createObjectStore("drafts");
        request.onsuccess = () => resolve(request.result);
        request.onerror = () => reject(request.error);
    });
    async function storage(mode, operation) {
        const db = await database;
        return new Promise((resolve, reject) => {
            const transaction = db.transaction("drafts", mode);
            const request = operation(transaction.objectStore("drafts"));
            transaction.oncomplete = () => resolve(request.result);
            transaction.onabort = () => reject(transaction.error);
        });
    }
    function snapshot(data = new FormData(form)) {
        return Array.from(data).filter(([name, value]) =>
            name !== "csrfmiddlewaretoken" && (!(value instanceof File) || value.name)
        );
    }
    let saving = false;
    const saveLocally = data => storage("readwrite", store => store.put(data, key));
    function backup() {
        if (!saving && restore.hidden) saveLocally(snapshot()).catch(() => {
            status.textContent = "לא ניתן לשמור עותק במכשיר. השאירו את המסך פתוח עד לסיום השמירה.";
        });
    }
    storage("readonly", store => store.get(key)).then(entries => {
        if (!entries) return;
        restore.hidden = false;
        restore.addEventListener("click", () => {
            const values = new FormData();
            entries.forEach(([name, value]) => values.append(name, value));
            if (values.get("areas-INITIAL_FORMS") !== form.elements["areas-INITIAL_FORMS"].value) {
                status.textContent = "מבנה הדו״ח השתנה מאז שמירת העותק במכשיר.";
                return;
            }
            while (Number(total.value) < Number(values.get(total.name))) addArea();
            for (const input of form.elements) {
                if (!input.name || input.disabled || input.name === "csrfmiddlewaretoken") continue;
                const value = values.get(input.name);
                if (input.type === "checkbox") {
                    input.checked = values.getAll(input.name).includes(input.value);
                } else if (input.type === "file" && value instanceof File) {
                    const transfer = new DataTransfer();
                    transfer.items.add(value);
                    input.files = transfer.files;
                } else if (typeof value === "string") {
                    input.value = value;
                }
            }
            for (const input of form.querySelectorAll('select, input[type="file"]')) {
                if (input.type !== "file" || input.files.length) input.dispatchEvent(new Event("change"));
            }
            restore.hidden = true;
            status.textContent = "הטיוטה שוחזרה מהמכשיר.";
            backup();
        });
    }).catch(() => {});
    form.addEventListener("input", backup);
    form.addEventListener("change", backup);
    form.querySelector("[data-add-area]").addEventListener("click", backup);
    form.addEventListener("submit", async event => {
        event.preventDefault();
        if (saving) return;
        const payload = new FormData(form);
        saving = true;
        submit.disabled = true;
        const controls = Array.from(form.elements).filter(input => !input.disabled);
        controls.forEach(input => { input.disabled = true; });
        status.textContent = "שומרים טיוטה… אם השרת נרדם, השמירה עשויה לקחת כדקה.";
        try {
            try { await saveLocally(snapshot(payload)); } catch { /* Keep the open form as a fallback. */ }
            const response = await fetch(form.action || location.href, {
                method: "POST", body: payload, headers: {"Accept": "application/json"},
                signal: AbortSignal.timeout(120000),
            });
            const result = await response.json();
            if (!response.ok || !result.saved) {
                status.textContent = result.error || "השמירה טרם אושרה. הטופס נשאר פתוח ואפשר לנסות שוב.";
                return;
            }
            try { await storage("readwrite", store => store.delete(key)); } catch { /* The server confirmed the save. */ }
            location.assign(result.url);
        } catch {
            status.textContent = "השמירה טרם אושרה. הטופס נשאר פתוח. המתינו שהשרת יעלה ונסו שוב.";
        } finally {
            controls.forEach(input => { input.disabled = false; });
            submit.disabled = false;
            saving = false;
        }
    });
}
