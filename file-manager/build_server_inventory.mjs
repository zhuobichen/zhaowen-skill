import fs from "node:fs/promises";
import { pathToFileURL } from "node:url";

const { Workbook, SpreadsheetFile } = await import(
  pathToFileURL(
    "C:\\Users\\chenlizhuo\\.cache\\codex-runtimes\\codex-primary-runtime\\dependencies\\node\\node_modules\\@oai\\artifact-tool\\dist\\artifact_tool.mjs",
  ).href,
);

const sourcePath =
  "C:\\Users\\chenlizhuo\\.codex\\attachments\\15a8776b-019a-4c4d-a658-23ceebc1b775\\pasted-text.txt";
const outputDir =
  "E:\\CodeProject\\server_manager\\outputs\\01a05ab7-dbeb-79e2-aed6-78ec5227b273";
const outputPath = `${outputDir}\\server_inventory.xlsx`;
const previewPath = `${outputDir}\\server_inventory_preview.png`;

const raw = await fs.readFile(sourcePath, "utf8");
const lines = raw
  .split(/\r?\n/)
  .map((line) => line.replace(/\r$/, ""))
  .filter((line) => line.trim().length > 0);

const headers = [
  "设备/厂商",
  "系统版本",
  "IP地址",
  "SSH登录用户名",
  "SSH登录密码",
  "管理员密码",
  "管理端用户名",
  "管理端密码",
  "备注",
];

const rows = lines.slice(1).map((line) => {
  const cells = line.split("\t");
  while (cells.length < headers.length) cells.push("");
  return cells.slice(0, headers.length).map((v) => v.trim());
});

const workbook = Workbook.create();
const sheet = workbook.worksheets.add("服务器清单");
const summary = workbook.worksheets.add("汇总");
const notes = workbook.worksheets.add("说明");

sheet.showGridLines = false;
summary.showGridLines = false;
notes.showGridLines = false;

const title = "服务器 SSH 连接信息清单";
sheet.getRange("A1:L1").merge();
sheet.getRange("A1").values = [[title]];
sheet.getRange("A1:L1").format = {
  fill: "#17365D",
  font: { bold: true, color: "#FFFFFF", size: 16 },
  horizontalAlignment: "center",
  verticalAlignment: "center",
};
sheet.getRange("A1:L1").format.rowHeight = 30;

const enhancedHeaders = [
  ...headers,
  "记录状态",
  "SSH命令示例",
  "敏感信息",
];
sheet.getRange("A3:L3").values = [enhancedHeaders];
sheet.getRange("A4:L4").values = [
  [
    ...rows[0],
    null,
    null,
    "含密码，请限制访问",
  ],
];
if (rows.length > 1) {
  sheet.getRange(`A5:I${rows.length + 3}`).values = rows.slice(1);
  sheet
    .getRange(`L5:L${rows.length + 3}`)
    .values = Array.from({ length: rows.length - 1 }, () => [
      "含密码，请限制访问",
    ]);
}

const lastRow = rows.length + 3;
sheet.getRange(`J4`).formulas = [[
  '=IF(C4="","缺少IP",IF(OR(D4="",E4=""),"SSH信息不完整",IF(OR(F4="已损失",G4="已损失",H4="已损失",I4="已损失"),"已损失","待核验")))',
]];
if (lastRow > 4) sheet.getRange(`J4:J${lastRow}`).fillDown();
sheet.getRange("K4").formulas = [['=IF(OR(C4="",D4=""),"", "ssh "&D4&"@"&C4)']];
if (lastRow > 4) sheet.getRange(`K4:K${lastRow}`).fillDown();

sheet.getRange("A3:L3").format = {
  fill: "#1F4E78",
  font: { bold: true, color: "#FFFFFF" },
  horizontalAlignment: "center",
  verticalAlignment: "center",
  wrapText: true,
  borders: { preset: "all", style: "thin", color: "#B4C7E7" },
};
sheet.getRange(`A4:L${lastRow}`).format = {
  verticalAlignment: "center",
  borders: { preset: "all", style: "thin", color: "#D9E2F3" },
};
sheet.getRange(`C4:C${lastRow}`).format.numberFormat = "@";
sheet.getRange(`I4:L${lastRow}`).format.wrapText = true;
sheet.getRange(`A4:I${lastRow}`).format.font = { color: "#222222" };
sheet.getRange(`E4:F${lastRow}`).format.font = { color: "#9C0006" };
sheet.getRange(`H4:H${lastRow}`).format.font = { color: "#9C0006" };
sheet.getRange(`J4:J${lastRow}`).conditionalFormats.add("containsText", {
  text: "已损失",
  format: { fill: "#F4CCCC", font: { color: "#990000", bold: true } },
});
sheet.getRange(`J4:J${lastRow}`).conditionalFormats.add("containsText", {
  text: "SSH信息不完整",
  format: { fill: "#FFF2CC", font: { color: "#7F6000", bold: true } },
});
sheet.getRange(`J4:J${lastRow}`).conditionalFormats.add("containsText", {
  text: "待核验",
  format: { fill: "#D9EAD3", font: { color: "#274E13" } },
});

const table = sheet.tables.add(`A3:L${lastRow}`, true, "ServerInventory");
table.style = "TableStyleMedium2";
table.showFilterButton = true;
sheet.freezePanes.freezeRows(3);

const widths = {
  A: 18, B: 15, C: 16, D: 18, E: 18, F: 18,
  G: 18, H: 20, I: 16, J: 16, K: 28, L: 18,
};
for (const [col, width] of Object.entries(widths)) {
  sheet.getRange(`${col}:${col}`).format.columnWidth = width;
}

summary.getRange("A1:F1").merge();
summary.getRange("A1").values = [["服务器信息汇总"]];
summary.getRange("A1:F1").format = {
  fill: "#17365D",
  font: { bold: true, color: "#FFFFFF", size: 16 },
  horizontalAlignment: "center",
};
summary.getRange("A3:B7").values = [
  ["指标", "数量"],
  ["服务器记录总数", null],
  ["已损失", null],
  ["SSH信息不完整", null],
  ["待核验", null],
];
summary.getRange("B4").formulas = [[`=COUNTA('服务器清单'!$C$4:$C$${lastRow})`]];
summary.getRange("B5").formulas = [[`=COUNTIF('服务器清单'!$J$4:$J$${lastRow},"已损失")`]];
summary.getRange("B6").formulas = [[`=COUNTIF('服务器清单'!$J$4:$J$${lastRow},"SSH信息不完整")`]];
summary.getRange("B7").formulas = [[`=COUNTIF('服务器清单'!$J$4:$J$${lastRow},"待核验")`]];
summary.getRange("A3:B3").format = {
  fill: "#1F4E78",
  font: { bold: true, color: "#FFFFFF" },
  horizontalAlignment: "center",
};
summary.getRange("A4:B7").format.borders = {
  preset: "all",
  style: "thin",
  color: "#D9E2F3",
};

const vendors = [...new Set(rows.map((r) => r[0]).filter(Boolean))].sort();
summary.getRange(`D3:E${vendors.length + 3}`).values = [
  ["设备/厂商", "记录数"],
  ...vendors.map((v) => [v, null]),
];
vendors.forEach((_, i) => {
  const row = i + 4;
  summary.getRange(`E${row}`).formulas = [[
    `=COUNTIF('服务器清单'!$A$4:$A$${lastRow},D${row})`,
  ]];
});
summary.getRange("D3:E3").format = {
  fill: "#1F4E78",
  font: { bold: true, color: "#FFFFFF" },
  horizontalAlignment: "center",
};
summary.getRange(`D4:E${vendors.length + 3}`).format.borders = {
  preset: "all",
  style: "thin",
  color: "#D9E2F3",
};
summary.getRange("A:A").format.columnWidth = 24;
summary.getRange("B:B").format.columnWidth = 14;
summary.getRange("D:D").format.columnWidth = 24;
summary.getRange("E:E").format.columnWidth = 14;
summary.freezePanes.freezeRows(3);

notes.getRange("A1:D1").merge();
notes.getRange("A1").values = [["数据整理说明"]];
notes.getRange("A1:D1").format = {
  fill: "#17365D",
  font: { bold: true, color: "#FFFFFF", size: 16 },
  horizontalAlignment: "center",
};
notes.getRange("A3:B8").values = [
  ["项目", "说明"],
  ["数据来源", "用户提供的 pasted-text.txt"],
  ["字段规范", "将原始 9 列拆分为设备/系统/IP/SSH/管理员/管理端/备注字段"],
  ["记录状态", "根据 IP、SSH 用户名/密码及备注自动判断"],
  ["SSH命令示例", "根据 SSH 用户名和 IP 自动生成，可直接复制后补充端口/密钥参数"],
  ["安全提醒", "工作簿含明文密码，建议仅保存于受控位置，必要时另行加密或放入密码管理器"],
];
notes.getRange("A3:B3").format = {
  fill: "#1F4E78",
  font: { bold: true, color: "#FFFFFF" },
};
notes.getRange("A4:B8").format = {
  wrapText: true,
  verticalAlignment: "top",
  borders: { preset: "all", style: "thin", color: "#D9E2F3" },
};
notes.getRange("A:A").format.columnWidth = 20;
notes.getRange("B:B").format.columnWidth = 90;
notes.getRange("A4:B8").format.rowHeight = 34;

await fs.mkdir(outputDir, { recursive: true });
const preview = await workbook.render({
  sheetName: "服务器清单",
  range: `A1:L${Math.min(lastRow, 18)}`,
  scale: 1,
  format: "png",
});
await fs.writeFile(previewPath, new Uint8Array(await preview.arrayBuffer()));
const output = await SpreadsheetFile.exportXlsx(workbook);
await output.save(outputPath);

const check = await workbook.inspect({
  kind: "table",
  range: `服务器清单!A1:L${Math.min(lastRow, 12)}`,
  include: "values,formulas",
  tableMaxRows: 12,
  tableMaxCols: 12,
  maxChars: 5000,
});
console.log(check.ndjson);
const errors = await workbook.inspect({
  kind: "match",
  searchTerm: "#REF!|#DIV/0!|#VALUE!|#NAME\\?|#N/A",
  options: { useRegex: true, maxResults: 100 },
  summary: "final formula error scan",
});
console.log(errors.ndjson);
console.log(JSON.stringify({ outputPath, previewPath, rows: rows.length }));
