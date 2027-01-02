import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { spawnSync } from "node:child_process";
import vm from "node:vm";

const html = readFileSync(new URL("../index.html", import.meta.url), "utf8");
const inline = html.match(/<script>([\s\S]*?)<\/script>/)?.[1];
assert.ok(inline, "index.html must contain the application script");
const syntax = spawnSync(process.execPath, ["--check"], { input: inline, encoding: "utf8" });
assert.equal(syntax.status, 0, syntax.stderr || "Application JavaScript syntax check failed");

const categoryStart = inline.indexOf("function categoryValues");
const categoryEnd = inline.indexOf("function makeNames", categoryStart);
const gridStart = inline.indexOf("function buildFixedGrid");
const gridEnd = inline.indexOf("function newRound", gridStart);
assert.ok(categoryStart >= 0 && categoryEnd > categoryStart, "category helpers must be present");
assert.ok(gridStart >= 0 && gridEnd > gridStart, "grid builders must be present");

const players = [];
const rows = ["TSV 1860 München", "SV Werder Bremen", "Club C", "Club B"];
const cols = ["Club D", "Club E", "Club F"];
let serial = 0;
for (const row of rows) {
  for (const col of cols) {
    for (let n = 0; n < 2; n++) {
      const name = "Player " + (++serial);
      const stats = [row, col].map((club) => ({
        team: { name: club, country: "Germany" },
        statistics: { appearances: 4 },
      }));
      players.push({ id: "source:" + serial, name, statistics: {}, league_stats: stats });
      // Simulate the same player arriving from a second source under another ID.
      players.push({ id: "duplicate:" + serial, name, statistics: {}, league_stats: stats });
    }
  }
}
// Membership/career rows without positive match appearances must never count.
players.push({
  id: "membership-only",
  name: "Membership Only",
  statistics: {},
  league_stats: [],
  career_history: [{ club: "Club A" }, { club: "Club D" }],
  squad_memberships: [{ team: "Club A" }, { team: "Club D" }],
});

let randomState = 123456789;
const testMath = Object.create(Math);
testMath.random = () => {
  // Deterministic pseudo-random sequence: unlike a constant stub, this still
  // lets sampling loops select distinct clubs and terminate normally.
  randomState = (randomState * 48271) % 2147483647;
  return randomState / 2147483647;
};
const storage = new Map([["pfosten-grid-history-v1", JSON.stringify([
  { clubs: ["Club B"] },
  { clubs: ["TSV 1860 München"] },
])]]);
const localStorage = {
  getItem: (key) => storage.has(key) ? storage.get(key) : null,
  setItem: (key, value) => storage.set(key, value),
};
const context = {
  localStorage,
  players,
  categories: ["Verein", "Titel", "Nationalität", "Position", "Liga"],
  categoryCache: new WeakMap(),
  Math: testMath,
  norm: (value) => (value || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLocaleLowerCase().replace(/[^a-z0-9]/g, ""),
  gridClubDiversityOk: () => true,
};
vm.createContext(context);
vm.runInContext(inline.slice(categoryStart, categoryEnd) + inline.slice(gridStart, gridEnd), context);

assert.ok(
  context.gridReuseScore(["TSV 1860 München"], [], "Verein", "Titel") >
  context.gridReuseScore(["Club B"], [], "Verein", "Titel"),
  "the most recently used grid must receive the strongest repetition penalty"
);
context.rememberGrid(["Club C"], ["Club D"], "Verein", "Verein");
assert.ok(storage.get("pfosten-grid-history-v1").includes("Club C"),
  "new club grids must be persisted in local history");

assert.equal(context.playersForCell("Verein", "TSV 1860 München", "Verein", "Club D").length, 2,
  "duplicate source records must count as two unique players, not four");
assert.equal(context.playersForCell("Verein", "TSV 1860 München", "Verein", "Club D")
  .some((p) => p.name === "Membership Only"), false,
  "squad membership without appearance evidence must not count");

const grid = context.buildValidGrid("Verein", "Verein", "hard");
assert.ok(grid, "a valid 3x3 club-vs-club grid should be generated");
assert.equal(grid.rows.length, 3);
assert.equal(grid.cols.length, 3);
assert.equal(new Set(grid.rows).size, 3, "row clubs must be distinct");
assert.equal(new Set(grid.cols).size, 3, "column clubs must be distinct");
assert.ok(grid.rows.every((club) => !grid.cols.includes(club)), "row and column clubs must not overlap");
const featuredGrid = context.buildValidGrid("Verein", "Verein", "hard", true, ["TSV 1860 München"]);
assert.ok(featuredGrid, "a scheduled featured-club grid should be generated when 1860 has enough verified overlaps");
assert.ok([...featuredGrid.rows, ...featuredGrid.cols].includes("TSV 1860 München"),
  "the scheduled featured-club grid must include TSV 1860 München");
const werderGrid = context.buildValidGrid("Verein", "Verein", "hard", true, ["SV Werder Bremen"]);
assert.ok(werderGrid && [...werderGrid.rows, ...werderGrid.cols].includes("SV Werder Bremen"),
  "Werder edition should include SV Werder Bremen when verified overlaps exist");
const fanDuelGrid = context.buildValidGrid("Verein", "Verein", "hard", true, ["TSV 1860 München", "SV Werder Bremen"]);
assert.ok(fanDuelGrid, "fan duel should generate when both clubs have verified overlaps");
assert.ok([...fanDuelGrid.rows, ...fanDuelGrid.cols].includes("TSV 1860 München"));
assert.ok([...fanDuelGrid.rows, ...fanDuelGrid.cols].includes("SV Werder Bremen"));
assert.ok([...grid.rows, ...grid.cols].includes("TSV 1860 München"),
  "when a valid 1860 grid exists, the club should be preferred rather than left to random chance");
assert.equal(grid.counts.length, 9);
assert.ok(grid.counts.every((count) => count >= 2), "all nine cells must meet hard difficulty");

assert.equal(context.hasPossibleThree(Array(9).fill(null), 2), true,
  "an empty board must still have possible winning lines");
assert.equal(context.hasPossibleThree([0, 1, 0, 0, 1, 1, 1, 0, 0], 2), false,
  "a blocked full board with no three-in-a-row must be a draw");
assert.equal(context.hasPossibleThree([0, 0, null, 1, 1, null, 0, 1, null], 2), true,
  "a board with at least one reachable line must not be declared a draw");

const randomGrid = context.buildRandomCategoryGrid("Zufall", "Zufall", "hard");
assert.ok(randomGrid, "random categories must still produce a valid grid");
assert.equal(randomGrid.grid.counts.length, 9);
assert.ok(randomGrid.grid.counts.every((count) => count >= 2),
  "every random grid cell must meet the selected minimum solution count");

const finishMoveSource = inline.match(/function finishMove\([\s\S]*?\n\}/)?.[0] || "";
assert.match(finishMoveSource, /if\(won\)game\.scores\[owner\]\+\+/,
  "a point must be awarded only when a grid is won");
assert.equal((finishMoveSource.match(/game\.scores\[owner\]\+\+/g) || []).length, 1,
  "one winning grid must award exactly one point, not one point per correct answer");

const achievements = JSON.parse(readFileSync(new URL("../data/achievements.json", import.meta.url), "utf8"));
const players1860 = achievements.players.filter((p) => (p.clubs || []).some((c) => c.name === "TSV 1860 München"));
assert.ok(players1860.length >= 4, "verified 1860 source records must be present");
for (const p of players1860) {
  const club = p.clubs.find((c) => c.name === "TSV 1860 München");
  assert.ok(club.verified === true && Number(club.appearance_count) > 0,
    p.name + " must have positive DFB-verified 1860 appearances");
  assert.ok(club.source_url && club.source_url.includes("dfb.de"),
    p.name + " must retain a direct DFB evidence URL");
  players.push({ id: "verified-1860:" + p.name, name: p.name, statistics: {},
    league_stats: [], verified_clubs: [club] });
  assert.equal(context.hasCategory(players.at(-1), "Verein", "TSV 1860 München"), true,
    p.name + " must qualify for TSV 1860 München in the Verein category");
}

console.log("Grid logic tests passed: evidence, 3x3 generation, random categories, blocked-grid draws, and round scoring.");
