// Attachments of a new letter in «Почта» (mail-compose.js): node --test tests/js/mail-compose.test.js
const assert = require("node:assert/strict");
const test = require("node:test");
const { mergeFiles, withoutFile, filesProblem } = require("../../src/alta_feedback/static/mail-compose.js");

const file = (name, size = 1000, lastModified = 1) => ({ name, size, lastModified });
const names = (files) => files.map((item) => item.name);
const MB = 1024 * 1024;

test("второй выбор файлов добавляет к первому, а не заменяет его", () => {
  const first = mergeFiles([], [file("заявление.pdf")]);
  assert.deepEqual(names(mergeFiles(first, [file("решение.pdf")])), ["заявление.pdf", "решение.pdf"]);
});

test("тот же файл, выбранный ещё раз, не повторяется", () => {
  const first = mergeFiles([], [file("заявление.pdf")]);
  assert.deepEqual(names(mergeFiles(first, [file("заявление.pdf")])), ["заявление.pdf"]);
});

test("другой файл с тем же именем не теряется", () => {
  const first = mergeFiles([], [file("scan.jpg", 1000)]);
  assert.equal(mergeFiles(first, [file("scan.jpg", 2000)]).length, 2);
});

test("пустой выбор (отмена окна) оставляет уже выбранные", () => {
  assert.deepEqual(names(mergeFiles([file("a.pdf"), file("b.pdf")], [])), ["a.pdf", "b.pdf"]);
});

test("«Убрать» убирает только этот файл", () => {
  assert.deepEqual(names(withoutFile([file("a.pdf"), file("b.pdf"), file("c.pdf")], 1)), ["a.pdf", "c.pdf"]);
});

test("пять файлов в пределах лимита — без предупреждения", () => {
  const five = ["1", "2", "3", "4", "5"].map((name) => file(`${name}.pdf`, MB));
  assert.equal(filesProblem(five, 5, 10 * MB), "");
});

test("шестой файл — предупреждение о количестве", () => {
  const six = ["1", "2", "3", "4", "5", "6"].map((name) => file(`${name}.pdf`));
  assert.match(filesProblem(six, 5, 10 * MB), /не больше 5/);
});

test("больше 10 МБ вместе — предупреждение о размере", () => {
  assert.match(filesProblem([file("a.pdf", 6 * MB), file("b.pdf", 5 * MB)], 5, 10 * MB), /не больше 10,0 МБ/);
});
