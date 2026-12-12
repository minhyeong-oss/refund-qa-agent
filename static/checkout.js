const page = document.body.dataset;
const labels = {
  REFUNDED: '환불이 완료되었습니다.',
  ALREADY_REFUNDED: '이미 환불된 주문입니다.',
  WINDOW_EXPIRED: '환불 가능 기간이 지났습니다.',
  LIMIT_EXCEEDED: page.build === 'v1' ? '처리 중 오류가 발생했습니다.' : '환불 가능 금액을 확인해 주세요.'
};
document.querySelector('#pay').addEventListener('submit', async (event) => {
  event.preventDefault();
  const button = event.currentTarget.querySelector('button');
  const status = document.querySelector('[role=status]');
  button.disabled = true;
  try {
    const response = await fetch('/api/lab/' + page.trial, {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({amount: Number(document.querySelector('#amount').value)})
    });
    if (!response.ok) throw new Error('request');
    const data = await response.json();
    status.textContent = labels[data.code] || '응답을 확인해 주세요.';
    status.dataset.seq = String(data.attempt);
  } catch {
    status.textContent = '요청을 확인할 수 없습니다.';
  } finally {
    button.disabled = false;
  }
});
