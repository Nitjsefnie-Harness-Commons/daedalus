// Fill a React-controlled <input>. React wraps the element's `value` setter, so a plain
// assignment leaves React state stale and never fires onChange; the prototype's native
// setter plus an 'input' event is what React's delegated listener sees.
// Template vars (python str.replace): __SELECTOR__ (CSS selector), __VALUE__ (escape
// backslashes and single quotes before substituting).

function setReactInput(el, value) {
  const proto = Object.getPrototypeOf(el);
  const setter = Object.getOwnPropertyDescriptor(proto, 'value').set;
  setter.call(el, value);
  el.dispatchEvent(new Event('input', { bubbles: true }));
  el.dispatchEvent(new Event('change', { bubbles: true }));
}

const input = document.querySelector('__SELECTOR__');
let result = 'NO_INPUT';
if (input) {
  setReactInput(input, '__VALUE__');
  result = 'filled len=' + input.value.length;
}
result;
