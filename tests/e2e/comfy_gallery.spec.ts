import { expect, test } from "@playwright/test";

test("edits ComfyUI workflow parameter schema, filters gallery, opens lightbox, and replays parameters", async ({
  page,
}) => {
  await page.goto("/");
  await page.getByLabel("Username").fill("nexus-e2e");
  await page.getByLabel("Password").fill("browser-fixture-password");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "Registered apps" }),
  ).toBeVisible();

  await page.getByRole("button", { name: "Workflows", exact: true }).click();
  await expect(page).toHaveURL(/\/workflows$/);
  await expect(
    page.getByRole("combobox", { name: "Workflow", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("combobox", { name: "Filter gallery by workflow" }),
  ).toBeVisible();

  // Open parameter schema editor on seeded workflow and auto-detect parameters
  await page.getByRole("button", { name: "Parameters", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: /Workflow parameter form schema/ }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Auto-detect from graph" }).click();
  await page.getByRole("button", { name: "Save parameters" }).click();
  await expect(page.getByText(/4 params/)).toBeVisible();

  // Verify gallery card and search filter
  await expect(page.getByText("mountain_01.png")).toBeVisible();
  await expect(page.getByText("prompt: golden sunrise peak")).toBeVisible();
  await page
    .getByPlaceholder("Search prompt, filename, or workflow…")
    .fill("sunrise");
  await expect(page.getByText("mountain_01.png")).toBeVisible();

  // Open lightbox preview and replay parameters into run form
  await page.getByRole("button", { name: "Preview mountain_01.png" }).click();
  const dialog = page.getByRole("dialog", { name: "mountain_01.png" });
  await expect(dialog).toBeVisible();
  await dialog.getByRole("button", { name: "Replay parameters" }).click();
  await expect(dialog).toBeHidden();

  await expect(
    page.getByText("Loaded parameters from gallery into the run form."),
  ).toBeVisible();
  await expect(page.getByLabel("prompt (#1)")).toHaveValue(
    "golden sunrise peak",
  );

  // Switch to Chinese and verify gallery & parameter headings
  await page.getByLabel("Language").selectOption("zh-CN");
  await expect(
    page.getByRole("combobox", { name: "按工作流筛选作品" }),
  ).toBeVisible();
  await expect(page.getByRole("heading", { name: /作品画廊/ })).toBeVisible();
  await expect(page.getByRole("heading", { name: "运行参数" })).toBeVisible();
});
