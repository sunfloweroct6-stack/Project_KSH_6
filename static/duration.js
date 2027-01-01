// datetime-local represents Seoul wall time. Arithmetic is independent of browser timezone.
(() => {
  const form = document.querySelector('.run-form');
  if (!form) return;
  const box = form.querySelector('.duration');
  const start = form.elements.started_at;
  const end = form.elements.ended_at;
  const custom = box.querySelector('input');
  const note = box.querySelector('.duration-note');
  const buttons = box.querySelectorAll('button');
  let minutes = null;
  function select(active) {
    for (const b of buttons) b.setAttribute('aria-pressed', String(b === active));
  }
  function manual() {
    minutes = null;
    select(null);
    custom.value = '';
    custom.setCustomValidity('');
    const diff = (end.valueAsNumber - start.valueAsNumber) / 60000;
    note.textContent = Number.isInteger(diff) && diff > 0
      ? '직접 입력한 시간 · ' + diff + '분'
      : '소요 시간을 선택하면 종료 일시가 자동으로 입력됩니다.';
  }
  function calculate() {
    if (minutes === null) return;
    custom.setCustomValidity('');
    end.value = '';
    if (!Number.isSafeInteger(minutes) || minutes < 1) {
      note.textContent = '1분 이상의 정수를 입력하세요.';
      custom.setCustomValidity(note.textContent);
      return;
    }
    if (!Number.isFinite(start.valueAsNumber) || !start.validity.valid) {
      note.textContent = '시작 일시를 분 단위로 입력하세요.';
      return;
    }
    const result = new Date(start.valueAsNumber + minutes * 60000);
    if (!(result.getUTCFullYear() <= 9999)) {
      note.textContent = '종료 연도가 9999년을 넘습니다. 시간을 줄여 주세요.';
      return;
    }
    end.value = result.toISOString().slice(0,16);
    note.textContent = minutes + '분 후 종료 · ' + end.value.replace('T',' ') + ' (서울)';
  }
  for (const b of buttons) b.addEventListener('click', () => {
    custom.value = '';
    minutes = Number(b.dataset.min);
    select(b);
    calculate();
  });
  custom.addEventListener('input', () => {
    select(null);
    if (!custom.value && !custom.validity.badInput) {
      end.value = '';
      manual();
      return;
    }
    minutes = custom.valueAsNumber;
    calculate();
  });
  start.addEventListener('input', () => minutes === null ? manual() : calculate());
  end.addEventListener('input', manual);
  manual();
  box.hidden = false;
})();
