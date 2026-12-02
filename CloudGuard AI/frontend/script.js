// CloudGuard AI authentication and landing-page interactions.
'use strict';
const TOKEN_KEY = 'token';
function showFormError(form, message) {
  let box = form.querySelector('.form-error');
  if (!box) { box = document.createElement('p'); box.className = 'form-error'; box.style.cssText = 'color:#C51D26;margin:10px 0;font-size:13px'; form.prepend(box); }
  box.textContent = message;
}
async function parseResponse(response) {
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.detail || `Request failed (${response.status})`);
  return data;
}
function startMonitoring() { window.location.href = 'login.html'; }
document.querySelectorAll('nav a').forEach(link => link.addEventListener('click', function(event) {
  const target = document.querySelector(this.getAttribute('href'));
  if (target) { event.preventDefault(); target.scrollIntoView({ behavior: 'smooth' }); }
}));
const login = document.querySelector('#loginForm');
if (login) login.addEventListener('submit', async event => {
  event.preventDefault();
  const button = login.querySelector('button[type="submit"]'); button.disabled = true;
  try {
    const form = new URLSearchParams();
    form.set('username', login.elements.email.value.trim());
    form.set('password', login.elements.password.value);
    const data = await parseResponse(await fetch('/auth/token', { method: 'POST', headers: { 'Content-Type': 'application/x-www-form-urlencoded' }, body: form }));
    localStorage.setItem(TOKEN_KEY, data.access_token);
    window.location.href = 'dashboard.html';
  } catch (error) { showFormError(login, error.message); }
  finally { button.disabled = false; }
});
const signup = document.querySelector('#signupForm');
if (signup) signup.addEventListener('submit', async event => {
  event.preventDefault();
  const button = signup.querySelector('button[type="submit"]'); button.disabled = true;
  try {
    const name = signup.elements.name.value.trim(), email = signup.elements.email.value.trim();
    const password = signup.elements.password.value;
    if (password !== signup.elements.confirmPassword.value) throw new Error('Passwords do not match.');
    const data = await parseResponse(await fetch('/auth/signup', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name, email, password }) }));
    localStorage.setItem(TOKEN_KEY, data.access_token);
    window.location.href = 'dashboard.html';
  } catch (error) { showFormError(signup, error.message); }
  finally { button.disabled = false; }
});
if (location.pathname.endsWith('/dashboard.html') && !localStorage.getItem(TOKEN_KEY)) location.replace('login.html');
