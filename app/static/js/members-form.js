// The student number only applies to students: disable it (rather than hide it, which moves the form
// around) while "Non-student" is chosen. A disabled field isn't submitted; the server ignores it anyway.
const number = document.getElementById("student_number");
const kinds = document.querySelectorAll('input[name="kind"]');

function sync() {
  const chosen = [...kinds].find((r) => r.checked);
  number.disabled = chosen?.value === "non-student";
}

if (number) {
  kinds.forEach((r) => r.addEventListener("change", sync));
  sync();
}
