import { expect, test } from "@playwright/test";

test("manages application passwords without returning them in the list", async ({
  page,
  context,
}) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await page.goto("/passwords");
  await page.getByLabel("Username").fill("nexus-e2e");
  await page.getByLabel("Password").fill("browser-fixture-password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(
    page.getByRole("heading", { name: "Password manager" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Add password" }).click();
  const editor = page
    .locator("form")
    .filter({ has: page.getByLabel("Application", { exact: true }) });
  await editor.getByLabel("Application").fill("Password fixture");
  await editor.getByLabel("Username").fill("fixture-admin");
  await editor
    .getByLabel("Password", { exact: true })
    .fill("fixture-only-password");
  await editor.getByRole("button", { name: "Save", exact: true }).click();

  const row = page.getByRole("row", { name: /Password fixture/ });
  const password = row.getByRole("textbox", { name: "Password" });
  await expect(row).toBeVisible();
  await expect(password).toHaveCount(0);
  const listing = await page.request.get("/api/v1/passwords");
  expect(listing.headers()["cache-control"]).toBe("no-store");
  expect(await listing.text()).not.toContain("fixture-only-password");
  await row.getByRole("button", { name: "Show password" }).click();
  await expect(password).toHaveValue("fixture-only-password");
  await row.getByRole("button", { name: "Copy password" }).click();
  await expect(row.getByRole("status")).toHaveText("Password copied.");
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(
    "fixture-only-password",
  );
  await row.getByRole("button", { name: "Hide password" }).click();
  await expect(password).toHaveCount(0);

  await row.getByRole("button", { name: "Edit password" }).click();
  await editor.getByLabel("Username").fill("updated-admin");
  await editor.getByRole("button", { name: "Save", exact: true }).click();
  await page.reload();
  await expect(row.getByText("updated-admin")).toBeVisible();
  await row.getByRole("button", { name: "Show password" }).click();
  await expect(password).toHaveValue("fixture-only-password");
  await page
    .getByRole("searchbox", { name: "Search applications or accounts" })
    .fill("no match");
  await expect(row).toHaveCount(0);
  await page
    .getByRole("searchbox", { name: "Search applications or accounts" })
    .clear();
  await expect(password).toHaveCount(0);
  page.once("dialog", (dialog) => void dialog.accept());
  await row.getByRole("button", { name: "Delete password" }).click();
  await expect(row).toHaveCount(0);
});
