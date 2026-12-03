"use strict";

{
    const themeStorageKey = "theme";

    function setTheme(theme) {
        document.documentElement.dataset.theme = theme;
        localStorage.setItem(themeStorageKey, theme);
    }

    const savedTheme = localStorage.getItem(themeStorageKey);
    const initialTheme =
        savedTheme === "light" || savedTheme === "dark"
            ? savedTheme
            : window.matchMedia("(prefers-color-scheme: dark)").matches
              ? "dark"
              : "light";

    setTheme(initialTheme);

    document.querySelectorAll(".theme-toggle").forEach((button) => {
        button.addEventListener("click", () => {
            setTheme(
                document.documentElement.dataset.theme === "dark"
                    ? "light"
                    : "dark",
            );
        });
    });
}
