(() => {
  "use strict";

  const initPasswordToggles = () => {
    document.querySelectorAll(".auth-pw-toggle").forEach((btn) => {
      const targetId = btn.dataset.target;
      const input = targetId ? document.getElementById(targetId) : null;
      if (!input) return;

      btn.addEventListener("click", () => {
        const showing = input.type === "text";
        input.type = showing ? "password" : "text";
        btn.setAttribute("aria-pressed", String(!showing));
        btn.setAttribute("aria-label", showing ? "Show password" : "Hide password");
        const icon = btn.querySelector("i");
        if (icon) {
          icon.classList.toggle("fa-eye", showing);
          icon.classList.toggle("fa-eye-slash", !showing);
        }
        input.focus({ preventScroll: true });
      });
    });
  };

  const initConfirmPasswordCheck = () => {
    const form = document.querySelector("[data-auth-confirm-form]");
    if (!form) return;

    const pwInput = form.querySelector("#password");
    const confirmInput = form.querySelector("#confirm_password");
    const confirmField = confirmInput ? confirmInput.closest(".field") : null;
    const feedback = form.querySelector("#auth-confirm-feedback");
    if (!pwInput || !confirmInput || !feedback) return;

    const checkMatch = (forceShow) => {
      const pw = pwInput.value;
      const cpw = confirmInput.value;

      if (!cpw && !forceShow) {
        feedback.textContent = "";
        feedback.className = "auth-field-feedback";
        feedback.hidden = true;
        confirmField?.classList.remove("is-invalid");
        confirmInput.removeAttribute("aria-invalid");
        return true;
      }

      if (pw !== cpw) {
        feedback.textContent = "Passwords do not match.";
        feedback.className = "auth-field-feedback is-error";
        feedback.hidden = false;
        confirmField?.classList.add("is-invalid");
        confirmInput.setAttribute("aria-invalid", "true");
        return false;
      }

      feedback.textContent = "Passwords match.";
      feedback.className = "auth-field-feedback is-ok";
      feedback.hidden = false;
      confirmField?.classList.remove("is-invalid");
      confirmInput.removeAttribute("aria-invalid");
      return true;
    };

    pwInput.addEventListener("input", () => {
      if (confirmInput.value) checkMatch(false);
    });
    confirmInput.addEventListener("input", () => checkMatch(false));

    form.addEventListener("submit", (event) => {
      if (!checkMatch(true)) {
        event.preventDefault();
        confirmInput.focus();
      }
    });
  };

  document.addEventListener("DOMContentLoaded", () => {
    initPasswordToggles();
    initConfirmPasswordCheck();
  });
})();
