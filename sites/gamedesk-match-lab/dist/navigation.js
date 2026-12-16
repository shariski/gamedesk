"use strict";

const reports = document.querySelector(".site-reports");

if (reports) {
  document.addEventListener("pointerdown", event => {
    if (reports.open && !reports.contains(event.target)) reports.open = false;
  });
  document.addEventListener("keydown", event => {
    if (reports.open && event.key === "Escape") {
      reports.open = false;
      reports.querySelector("summary").focus();
    }
  });
}
