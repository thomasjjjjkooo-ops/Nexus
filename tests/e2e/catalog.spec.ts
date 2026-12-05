import { expect, test } from "@playwright/test";

test("shows pinned templates and a Compose preview while withholding deployment without Docker", async ({
  page,
}) => {
  await page.goto("/");
  await page.getByLabel("Username").fill("nexus-e2e");
  await page.getByLabel("Password").fill("browser-fixture-password");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await page.getByRole("button", { name: "Catalog", exact: true }).click();
  const caddy = page
    .getByRole("article")
    .filter({ has: page.getByRole("heading", { name: "Caddy", exact: true }) });
  await caddy.getByRole("button", { name: "Configure" }).click();
  await page
    .getByRole("combobox", { name: "Version", exact: true })
    .selectOption("2.10.2");
  await page.getByRole("spinbutton").fill("18085");
  await page.getByRole("button", { name: "Check and preview" }).click();
  await expect(
    page.getByRole("heading", { name: "Deployment plan" }),
  ).toBeVisible();
  await expect(page.locator("pre")).toContainText("18085");
  await expect(page.locator("pre")).toContainText("@sha256:");
  await expect(page.locator("pre")).toContainText("caddy:2.10.2-alpine");
  await expect(
    page.getByRole("button", { name: "Deploy", exact: true }),
  ).toBeDisabled();
});

test("lists expanded AI templates, imports custom YAML, binds password vault secret, and deletes template", async ({
  page,
}) => {
  await page.goto("/");
  await page.getByLabel("Username").fill("nexus-e2e");
  await page.getByLabel("Password").fill("browser-fixture-password");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();

  // Save a password entry in Password Manager first.
  await page
    .getByRole("button", { name: "Password manager", exact: true })
    .click();
  await page.getByRole("button", { name: "Add password", exact: true }).click();
  const editor = page
    .locator("form")
    .filter({ has: page.getByLabel("Application", { exact: true }) });
  await editor.getByLabel("Application").fill("Catalog Secret App");
  await editor.getByLabel("Username").fill("svc");
  await editor
    .getByLabel("Password", { exact: true })
    .fill("e2e-vault-secret-value");
  await editor.getByRole("button", { name: "Save", exact: true }).click();
  await expect(page.getByText("Catalog Secret App")).toBeVisible();

  // Navigate to Catalog and verify new AI/ops templates are present.
  await page.getByRole("button", { name: "Catalog", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "vLLM", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "Qdrant", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "n8n", exact: true }),
  ).toBeVisible();

  // Import custom template using sample YAML.
  await page
    .getByRole("button", { name: "Import custom YAML", exact: true })
    .click();
  await page
    .getByRole("button", { name: "Load sample YAML", exact: true })
    .click();
  await page
    .getByRole("button", { name: "Import template", exact: true })
    .click();
  await expect(
    page.getByRole("heading", { name: /Configure · Custom Static Site/ }),
  ).toBeVisible();

  // Bind the saved password vault entry and preview Compose (redacted).
  await page
    .getByLabel("SITE_API_SECRET (Password vault binding)")
    .selectOption({ label: "Catalog Secret App (svc)" });
  await page
    .getByRole("button", { name: "Check and preview", exact: true })
    .click();
  await expect(page.locator("pre")).toContainText(
    "${NEXUS_SECRET_SITE_API_SECRET}",
  );
  await expect(page.locator("pre")).not.toContainText("e2e-vault-secret-value");

  // Delete the imported custom template.
  const customCard = page.getByRole("article").filter({
    has: page.getByRole("heading", { name: "Custom Static Site", exact: true }),
  });
  await customCard
    .getByRole("button", { name: "Delete template", exact: true })
    .click();
  await expect(customCard).toHaveCount(0);
});
