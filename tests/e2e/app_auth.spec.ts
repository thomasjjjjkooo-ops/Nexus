import { expect, test } from "@playwright/test";

test("manages universal app login portal for ComfyUI, authenticates end-to-end, and revokes session", async ({
  page,
}) => {
  await page.goto("/app-auth");
  await page.getByLabel("Username").fill("nexus-e2e");
  await page.getByLabel("Password").fill("browser-fixture-password");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();

  await expect(
    page.getByRole("heading", { name: "App login portal", exact: true }),
  ).toBeVisible();

  // Apply ComfyUI preset and create protected app profile.
  await page.getByRole("button", { name: "ComfyUI", exact: true }).click();
  await page
    .getByRole("button", { name: "Add protected app", exact: true })
    .click();

  const appsSection = page.locator("section", {
    has: page.getByRole("heading", {
      name: "Protected applications",
      exact: true,
    }),
  });
  const comfyRow = appsSection.getByRole("row", { name: /ComfyUI/ });
  await expect(comfyRow).toBeVisible();

  // Inspect generated Caddy, Nginx, and Traefik forward-auth config snippets.
  await comfyRow.getByRole("button", { name: "Proxy config" }).click();
  const snippet = page.getByTestId("proxy-snippet-code");
  await expect(snippet).toContainText("forward_auth");
  await page.getByRole("button", { name: "Nginx", exact: true }).click();
  await expect(snippet).toContainText("auth_request /__nexus_auth/verify;");
  await page.getByRole("button", { name: "Traefik", exact: true }).click();
  await expect(snippet).toContainText("forwardAuth:");
  await page.getByRole("button", { name: "Close", exact: true }).click();

  // Verify Simplified Chinese console labels.
  await page.getByLabel("Language").selectOption("zh-CN");
  await expect(
    page.getByRole("heading", { name: "应用登录网关", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "受保护的应用登录配置", exact: true }),
  ).toBeVisible();
  await page.getByLabel("语言").selectOption("en");

  // Open the standalone Nexus Universal Login Page for ComfyUI.
  await page.goto("/__nexus_auth/login?app=comfyui");
  await expect(
    page.getByRole("heading", { name: "Sign in to ComfyUI", exact: true }),
  ).toBeVisible();

  // Switch universal login page to Simplified Chinese and test wrong password.
  await page.getByRole("link", { name: "简体中文", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "登录 ComfyUI", exact: true }),
  ).toBeVisible();
  await page.getByLabel("用户名").fill("nexus-e2e");
  await page.getByLabel("密码").fill("wrong-password-123");
  await page.getByRole("button", { name: "登录", exact: true }).click();
  await expect(page.getByRole("alert")).toContainText("用户名或密码不正确");

  // Sign in with valid Nexus account on universal login page.
  await page.getByLabel("用户名").fill("nexus-e2e");
  await page.getByLabel("密码").fill("browser-fixture-password");
  await page.getByRole("button", { name: "登录", exact: true }).click();
  await expect(page.getByRole("status")).toContainText("身份验证成功");

  // Verify forward-auth endpoint authorizes the browser session and injects headers.
  const verifyOk = await page.request.get("/__nexus_auth/verify?app=comfyui");
  expect(verifyOk.status()).toBe(200);
  expect(verifyOk.headers()["x-nexus-user"]).toBe("nexus-e2e");

  // Return to Nexus console, verify active portal session appears, and revoke it.
  await page.goto("/app-auth");
  const sessionsSection = page.locator("section", {
    has: page.getByRole("heading", {
      name: "Active app login sessions",
      exact: true,
    }),
  });
  const sessionRow = sessionsSection.getByRole("row", { name: /comfyui/ });
  await expect(sessionRow).toBeVisible();
  await sessionRow.getByRole("button", { name: "Revoke", exact: true }).click();
  await expect(sessionRow).toBeHidden();

  // Forward-auth endpoint now rejects the revoked session.
  const verifyAfterRevoke = await page.request.get(
    "/__nexus_auth/verify?app=comfyui&mode=status",
  );
  expect(verifyAfterRevoke.status()).toBe(401);
});
