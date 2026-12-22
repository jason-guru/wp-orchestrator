const {test,expect}=require('@playwright/test');
test('homepage renders without fatal errors or horizontal overflow', async ({page},info)=>{
  const errors=[]; page.on('pageerror', e=>errors.push(e.message));
  const response=await page.goto('/', {waitUntil:'domcontentloaded'});
  expect(response.status()).toBe(200);
  await expect(page.locator('body')).toBeVisible();
  expect(await page.locator('body').innerText()).not.toMatch(/error establishing a database connection|there has been a critical error/i);
  await page.evaluate(()=>document.fonts.ready);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+2)).toBe(true);
  expect(errors).toEqual([]);
  await page.screenshot({path:info.outputPath('homepage.png'),fullPage:true});
});
test('WordPress login page responds',async ({page})=>{
  const response=await page.goto('/wp-login.php'); expect(response.status()).toBe(200);
  await expect(page.locator('#user_login')).toBeVisible();
});
