"use strict";

const matchFile = document.getElementById("match-file");
const fileInput = document.getElementById("local-file");
const fileName = document.getElementById("recording-name");
const fileStatus = document.getElementById("recording-status");
const recording = document.getElementById("local-recording");
let recordingUrl;

function releaseRecording() {
  if (!recordingUrl) return;
  recording.pause();
  recording.removeAttribute("src");
  recording.load();
  recording.hidden = true;
  URL.revokeObjectURL(recordingUrl);
  recordingUrl = undefined;
}

function showSelectedMatch() {
  releaseRecording();
  fileInput.value = "";
  fileName.textContent = matchFile.value;
  fileStatus.textContent = "";
}

matchFile.addEventListener("change", showSelectedMatch);
fileInput.addEventListener("change", () => {
  releaseRecording();
  const file = fileInput.files[0];
  if (!file) return;

  const listedMatch = Array.from(matchFile.options).find(option => option.value === file.name);
  if (listedMatch) {
    matchFile.value = listedMatch.value;
    fileName.textContent = listedMatch.value;
  }

  recordingUrl = URL.createObjectURL(file);
  recording.src = recordingUrl;
  recording.hidden = false;
  fileStatus.textContent = listedMatch
    ? "Rekaman siap diputar."
    : `Memutar ${file.name}. Nama file berbeda dari rekaman yang tercantum.`;
});

recording.addEventListener("error", () => {
  if (recordingUrl) fileStatus.textContent = "File tidak bisa diputar. Periksa file MP4 yang dipilih.";
});

showSelectedMatch();
