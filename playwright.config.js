const { defineConfig, devices } = require('@playwright/test');
// SITE_URL is required: `./wpctl url <site-slug>` prints it. Ports: 8088 (PHP 8.5) and the PHP compatibility
// stacks 8084/8083/8082 (orchestrator/runtime.py). Only local *.localhost sites are ever tested.
if (!process.env.SITE_URL) throw new Error('Set SITE_URL, e.g. SITE_URL=$(./wpctl url <site-slug>) npm run qa');
const baseURL = process.env.SITE_URL;
const url = new URL(baseURL);
if (url.protocol !== 'http:' || !url.hostname.endsWith('.localhost') || !['8088', '8084', '8083', '8082'].includes(url.port)) throw new Error('QA is restricted to local sites');
module.exports = defineConfig({
  testDir: './tests/browser', workers: 1, retries: 0, timeout: 30000,
  reporter: [['list'], ['html', {open:'never'}]],
  use: {baseURL, screenshot:'only-on-failure', trace:'retain-on-failure'},
  projects: [{name:'desktop',use:{...devices['Desktop Chrome']}},{name:'mobile',use:{...devices['iPhone 13'],defaultBrowserType:'chromium'}}]
});
