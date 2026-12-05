// Promise-returning debounce: every call made during the wait resolves with the last run's result.
export function debounce(fn, ms) {
  let timer;
  let waiting = [];
  return (...args) =>
    new Promise((resolve, reject) => {
      clearTimeout(timer);
      waiting.push({ resolve, reject });
      timer = setTimeout(async () => {
        const batch = waiting;
        waiting = [];
        try {
          const value = await fn(...args);
          batch.forEach((p) => p.resolve(value));
        } catch (err) {
          batch.forEach((p) => p.reject(err));
        }
      }, ms);
    });
}
