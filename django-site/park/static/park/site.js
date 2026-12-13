function bindReportTabs(container) {
    const tabs = Array.from(container.querySelectorAll(".tabs a"));
    let panel = container.querySelector("[data-report-panel]");
    let pending;
    const activeIndex = () => tabs.findIndex(tab => tab.hash === "#" + panel.id);

    function bindPanel() {
        tabs.forEach(tab => {
            if (tab.hash === "#" + panel.id) tab.setAttribute("aria-current", "true");
            else tab.removeAttribute("aria-current");
        });
        tabs[activeIndex()]?.scrollIntoView({block: "nearest", inline: "nearest"});

        let origin;
        panel.addEventListener("touchstart", event => {
            origin = event.touches.length === 1 && !event.target.closest("form") ? event.touches[0] : null;
        }, {passive: true});
        panel.addEventListener("touchend", event => {
            if (!origin) return;
            const point = event.changedTouches[0];
            const deltaX = point.clientX - origin.clientX;
            const deltaY = point.clientY - origin.clientY;
            origin = null;
            if (Math.abs(deltaX) < 55 || Math.abs(deltaX) < 1.5 * Math.abs(deltaY)) return;
            const next = tabs[activeIndex() + Math.sign(deltaX)];
            if (next) openPanel(next.href);
        }, {passive: true});

        const dates = panel.querySelector("[data-history]");
        if (dates) {
            dates.querySelector("button").hidden = true;
            dates.addEventListener("change", () => {
                const url = new URL(dates.action);
                url.search = new URLSearchParams(new FormData(dates));
                openPanel(url, "select");
            });
        }
    }

    async function openPanel(url, focus = null) {
        pending?.abort();
        const controller = new AbortController();
        pending = controller;
        panel.setAttribute("aria-busy", "true");
        try {
            const response = await fetch(url, {
                headers: {"X-Report-Panel": "1"}, signal: controller.signal,
            });
            if (!response.ok) throw new Error("Report panel request failed");
            const fragment = document.createElement("template");
            fragment.innerHTML = await response.text();
            if (controller.signal.aborted) return;
            const next = fragment.content.querySelector("[data-report-panel]");
            if (!next) throw new Error("Report panel missing");
            panel.replaceWith(next);
            panel = next;
            history.replaceState(null, "", url);
            bindPanel();
            if (focus) panel.querySelector(focus)?.focus({preventScroll: true});
        } catch {
            if (!controller.signal.aborted) location.assign(url);
        } finally {
            if (pending === controller) {
                panel.removeAttribute("aria-busy");
                pending = null;
            }
        }
    }

    tabs.forEach(tab => tab.addEventListener("click", event => {
        if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
        event.preventDefault();
        openPanel(tab.href, "h3");
    }));
    const selectHash = () => {
        const target = tabs.find(tab => tab.hash === location.hash);
        if (target && target.hash !== "#" + panel.id) openPanel(target.href);
    };
    window.addEventListener("hashchange", selectHash);
    bindPanel();
    selectHash();
}

const reportTabs = document.querySelector("[data-report-tabs]");
if (reportTabs) bindReportTabs(reportTabs);

function bindGateComponents(container) {
    container.querySelectorAll("[data-gate-component]").forEach(component => {
        const presence = component.querySelector("[data-presence] select");
        const feature = component.querySelector("[data-feature]");
        const select = feature.querySelector("select");
        const update = () => {
            feature.hidden = presence.value === "no";
            select.disabled = feature.hidden;
            if (feature.hidden) select.value = "";
        };
        presence.addEventListener("change", update);
        update();
    });
}

function updateGatePhotos(row, photos) {
    const list = row.querySelector("[data-saved-gate-photos]");
    const option = row.querySelector("[data-gate-photo-option]");
    const checked = new Set(Array.from(list.querySelectorAll("input:checked"), input => input.value));
    list.replaceChildren(...photos.map((photo, index) => {
        const item = option.content.cloneNode(true);
        const link = item.querySelector("a");
        const box = item.querySelector("input");
        link.href = photo.url;
        link.textContent = "צילום שטח " + (index + 1);
        box.name = list.dataset.savedGatePhotos;
        box.value = photo.id;
        box.checked = checked.has(box.value);
        item.querySelector("span").textContent = "הסרת " + link.textContent;
        return item;
    }));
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
    const groups = Array.from(survey.querySelectorAll("[data-prefix]"), bindSection);
    if (survey.dataset.state === "draft") enableDraftRecovery(survey, groups);
    setInterval(() => {
        if (document.visibilityState === "visible") {
            fetch(survey.dataset.pingUrl, {cache: "no-store"}).catch(() => {});
        }
    }, 5 * 60 * 1000);
} else {
    bindPhotoPreview(document);
    bindGateComponents(document);
}

function bindSection(section) {
    const prefix = section.dataset.prefix;
    const list = section.querySelector("[data-area-list]");
    const template = section.querySelector("[data-empty-area]");
    const total = survey.elements[prefix + "-TOTAL_FORMS"];
    const add = section.querySelector("[data-add-area]");
    const previous = new Map(Array.from(section.querySelectorAll("[data-previous]"), item => [
        item.dataset.previous, item.content,
    ]));
    const fields = () => Array.from(list.querySelectorAll("[data-area-form]"));
    const selectArea = row => row.querySelector("select[data-report-location]");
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
        add.disabled = active.length >= Number(survey.elements[prefix + "-MAX_NUM_FORMS"].value);
    };
    const bindArea = row => {
        bindPhotoPreview(row);
        bindGateComponents(row);
        const select = selectArea(row);
        const title = row.querySelector("[data-area-title]");
        const history = row.querySelector("[data-previous-report]");
        const update = () => {
            title.textContent = select.value ? select.selectedOptions[0].textContent : section.dataset.newLocationLabel;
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
    return {section, prefix, total, addArea, fields, add};
}

function enableDraftRecovery(form, groups) {
    const status = form.querySelector("[data-save-status]");
    const submit = form.querySelector('button[type="submit"]');
    const restore = form.querySelector("[data-restore-draft]");
    let key = form.dataset.draftKey;
    let draftKey = crypto.randomUUID();
    let revision = 0;
    let savedRevision = 0;
    const uploaded = new WeakSet();
    const formIndex = /^(areas|gates|zones)-\d+-/;
    function prepare() {
        const payload = new FormData(form);
        const rows = [];
        const sentFiles = [];
        Array.from(payload.keys()).filter(name => formIndex.test(name)).forEach(name => payload.delete(name));
        for (const {fields, prefix} of groups) {
            const groupRows = fields().filter(row =>
                row.querySelector('[name$="-id"]').value || !row.querySelector('[name$="-DELETE"]').checked
            );
            const rowId = row => Number(row.querySelector('[name$="-id"]').value) || Infinity;
            groupRows.sort((left, right) => rowId(left) - rowId(right));
            groupRows.forEach((row, index) => {
                const files = [];
                sentFiles.push(files);
                for (const input of row.querySelectorAll("[name]")) {
                    if (input.type === "checkbox" && !input.checked) continue;
                    const name = input.name.replace(formIndex, prefix + "-" + index + "-");
                    if (input.type === "file") {
                        for (const file of input.files) {
                            if (!uploaded.has(file)) { payload.append(name, file); files.push(file); }
                        }
                    } else if (input.type === "checkbox") {
                        payload.append(name, input.value);
                    } else {
                        payload.set(name, input.value);
                    }
                }
            });
            payload.set(prefix + "-INITIAL_FORMS", groupRows.filter(row => rowId(row) !== Infinity).length);
            payload.set(prefix + "-TOTAL_FORMS", groupRows.length);
            rows.push(...groupRows);
        }
        payload.set("draft_key", draftKey);
        return {payload, rows, sentFiles};
    }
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
    let queued = false;
    const saveLocally = data => storage("readwrite", store => store.put(data, key));
    function backup() {
        if (restore.hidden) saveLocally(snapshot(prepare().payload)).catch(() => {
            status.textContent = "לא ניתן לשמור עותק במכשיר. השאירו את המסך פתוח עד לסיום השמירה.";
        });
    }
    storage("readonly", store => store.get(key)).then(entries => {
        if (!entries) return;
        restore.hidden = false;
        restore.addEventListener("click", () => {
            const values = new FormData();
            entries.forEach(([name, value]) => values.append(name, value));
            draftKey = values.get("draft_key") || draftKey;
            if (groups.some(({prefix}) => {
                const name = prefix + "-INITIAL_FORMS";
                return (values.get(name) || "0") !== form.elements[name].value;
            })) {
                status.textContent = "מבנה הדו״ח השתנה מאז שמירת העותק במכשיר.";
                return;
            }
            for (const {total, addArea} of groups) {
                while (Number(total.value) < Number(values.get(total.name))) addArea();
            }
            for (const input of form.elements) {
                if (!input.name || (input.disabled && input.matches("[data-report-location]"))
                    || input.name === "csrfmiddlewaretoken") continue;
                const value = values.get(input.name);
                if (input.type === "checkbox") {
                    input.checked = values.getAll(input.name).includes(input.value);
                } else if (input.type === "file" && value instanceof File) {
                    const transfer = new DataTransfer();
                    values.getAll(input.name).forEach(file => transfer.items.add(file));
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
            changed();
        });
    }).catch(() => {});
    function changed() {
        revision += 1;
        backup();
    }
    form.addEventListener("input", changed);
    form.addEventListener("change", changed);
    for (const {section, add} of groups) {
        if (section.dataset.location === "gate") {
            section.addEventListener("change", event => {
                if (event.target.matches("select[data-report-location]") && event.target.value) save(false);
            });
        }
        add.addEventListener("click", () => {
            changed();
            save(false);
        });
    }
    setInterval(() => {
        if (document.visibilityState === "visible" && revision !== savedRevision) save(false);
    }, 5 * 60 * 1000);
    form.addEventListener("submit", event => {
        event.preventDefault();
        save(true);
    });

    async function save(manual) {
        if (saving) { queued = true; return; }
        if (!manual && !restore.hidden) return;
        const {payload, rows, sentFiles} = prepare();
        const sentRevision = revision;
        saving = true;
        submit.disabled = true;
        const areaSelectors = rows.map(row => row.querySelector("select[data-report-location]")).filter(
            input => input.value && !input.disabled,
        );
        areaSelectors.forEach(input => { input.disabled = true; });
        status.textContent = manual ? "שומרים טיוטה…" : "שמירה אוטומטית…";
        try {
            try { await saveLocally(snapshot(payload)); } catch { /* Keep the open form as a fallback. */ }
            const response = await fetch(form.action || location.href, {
                method: "POST", body: payload, headers: {"Accept": "application/json"},
                signal: AbortSignal.timeout(120000),
            });
            const result = await response.json();
            if (!response.ok || !result.saved) {
                status.textContent = result.error || "השמירה בשרת טרם אושרה.";
                return;
            }
            if (result.reopen) {
                rows.forEach(row => {
                    const area = row.querySelector("select[data-report-location]");
                    const id = result[row.closest("[data-prefix]").dataset.location + "_rows"][area.value];
                    if (id) {
                        row.querySelector('[name$="-id"]').value = id;
                        area.disabled = true;
                    }
                });
                form.action = result.url;
                history.replaceState(null, "", result.url);
                queued = true;
                return;
            }
            rows.forEach((row, index) => {
                const id = result.rows[index];
                row.querySelector('[name$="-id"]').value = id || "";
                row.querySelector("select[data-report-location]").disabled = Boolean(id);
                if (id) sentFiles[index].forEach(file => uploaded.add(file));
                if (row.querySelector("[data-saved-gate-photos]")) updateGatePhotos(row, result.photos[index]);
            });
            savedRevision = sentRevision;
            const previousKey = key;
            key = key.split(":")[0] + ":" + result.pk;
            form.action = result.url;
            history.replaceState(null, "", result.url);
            try {
                await storage("readwrite", store => store.delete(previousKey));
                if (revision !== sentRevision) await saveLocally(snapshot(prepare().payload));
            } catch { /* The server confirmed the submitted snapshot. */ }
            status.textContent = "הטיוטה נשמרה בשרת.";
            if (manual && revision === sentRevision) location.assign(result.url);
        } catch {
            status.textContent = "השמירה בשרת טרם אושרה. אפשר להמשיך למלא ולנסות שוב.";
        } finally {
            areaSelectors.forEach(input => { input.disabled = Boolean(input.closest("[data-area-form]").querySelector('[name$="-id"]').value); });
            submit.disabled = false;
            saving = false;
            if (revision !== sentRevision) backup();
            if (queued) {
                queued = false;
                save(false);
            }
        }
    }
}
