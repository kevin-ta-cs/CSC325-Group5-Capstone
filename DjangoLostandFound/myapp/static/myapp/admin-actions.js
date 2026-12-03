"use strict";

document.addEventListener("DOMContentLoaded", () => {
    const select = document.querySelector(
        '#changelist-form .actions select[name="action"]',
    );
    if (!select) {
        return;
    }

    const label = select.closest("label");
    const labelText = label
        ? Array.from(label.childNodes)
              .filter((node) => node.nodeType === Node.TEXT_NODE)
              .map((node) => node.textContent.trim())
              .join(" ")
              .replace(/:$/, "")
        : "Action";

    const picker = document.createElement("span");
    picker.className = "findit-action-picker";
    const visibleLabel = document.createElement("span");
    visibleLabel.className = "findit-action-label";
    visibleLabel.textContent = labelText ? `${labelText}:` : "Action:";
    if (label) {
        label.after(picker);
    } else {
        select.before(picker);
    }
    picker.append(visibleLabel, select);
    label?.remove();
    select.classList.add("findit-action-native-select");
    select.setAttribute("aria-hidden", "true");
    select.tabIndex = -1;

    const trigger = document.createElement("button");
    trigger.type = "button";
    trigger.className = "findit-action-trigger";
    trigger.setAttribute("aria-label", labelText || "Action");
    trigger.setAttribute("aria-haspopup", "menu");
    trigger.setAttribute("aria-expanded", "false");
    trigger.setAttribute("aria-controls", "findit-action-menu");

    const menu = document.createElement("div");
    menu.id = "findit-action-menu";
    menu.className = "findit-action-menu";
    menu.setAttribute("role", "menu");
    menu.hidden = true;

    const options = Array.from(select.options);
    const menuItems = options.map((option) => {
        const item = document.createElement("button");
        item.type = "button";
        item.setAttribute("role", "menuitemradio");
        item.setAttribute("aria-checked", "false");
        item.textContent = option.textContent.trim();
        item.disabled = option.disabled;
        item.addEventListener("click", () => {
            select.value = option.value;
            select.dispatchEvent(new Event("change", { bubbles: true }));
            syncSelection();
            closeMenu();
            trigger.focus();
        });
        menu.append(item);
        return item;
    });

    function syncSelection() {
        const selectedOption = select.selectedOptions[0];
        trigger.textContent = selectedOption
            ? selectedOption.textContent.trim()
            : labelText || "Action";
        menuItems.forEach((item, index) => {
            item.setAttribute(
                "aria-checked",
                String(options[index].value === select.value),
            );
        });
    }

    function closeMenu() {
        menu.hidden = true;
        trigger.setAttribute("aria-expanded", "false");
    }

    function openMenu() {
        menu.hidden = false;
        trigger.setAttribute("aria-expanded", "true");
        const selectedIndex = options.findIndex(
            (option) => option.value === select.value && !option.disabled,
        );
        const firstEnabledIndex = options.findIndex((option) => !option.disabled);
        menuItems[selectedIndex >= 0 ? selectedIndex : firstEnabledIndex]?.focus();
    }

    function moveFocus(currentItem, direction) {
        const enabledIndexes = options.reduce((indexes, option, index) => {
            if (!option.disabled) {
                indexes.push(index);
            }
            return indexes;
        }, []);
        if (!enabledIndexes.length) {
            return;
        }
        const currentIndex = enabledIndexes.indexOf(menuItems.indexOf(currentItem));
        const nextIndex =
            (currentIndex + direction + enabledIndexes.length) %
            enabledIndexes.length;
        menuItems[enabledIndexes[nextIndex]]?.focus();
    }

    trigger.addEventListener("click", () => {
        if (menu.hidden) {
            openMenu();
        } else {
            closeMenu();
        }
    });

    trigger.addEventListener("keydown", (event) => {
        if (event.key === "ArrowDown" || event.key === "ArrowUp") {
            event.preventDefault();
            openMenu();
            if (event.key === "ArrowUp") {
                menuItems.at(-1)?.focus();
            }
        }
    });

    menu.addEventListener("keydown", (event) => {
        const currentItem = event.target.closest('[role="menuitemradio"]');
        if (!currentItem) {
            return;
        }
        if (event.key === "ArrowDown" || event.key === "ArrowUp") {
            event.preventDefault();
            moveFocus(currentItem, event.key === "ArrowDown" ? 1 : -1);
        } else if (event.key === "Home" || event.key === "End") {
            event.preventDefault();
            const enabledItems = menuItems.filter((item) => !item.disabled);
            (event.key === "Home" ? enabledItems[0] : enabledItems.at(-1))?.focus();
        } else if (event.key === "Escape") {
            event.preventDefault();
            closeMenu();
            trigger.focus();
        } else if (event.key === "Tab") {
            closeMenu();
        }
    });

    document.addEventListener("click", (event) => {
        if (!picker.contains(event.target)) {
            closeMenu();
        }
    });
    select.addEventListener("change", syncSelection);

    picker.append(trigger, menu);
    syncSelection();
});
