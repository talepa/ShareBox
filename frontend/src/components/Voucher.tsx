/**
 * The product as an object: a ShareBox credit voucher. Main part = the grant's terms and meter,
 * perforated stub = the guest key. Sample values only.
 */
export default function Voucher({ compact = false }: { compact?: boolean }) {
  return (
    <figure
      className={compact ? "voucher compact" : "voucher"}
      aria-label="Example ShareBox credit: Aman lends Riya $5.00 for 3 hours on Anthropic models, 30 requests per minute. $3.10 used, 2 hours 14 minutes left. Riya's guest key works only through ShareBox and can be revoked any time."
    >
      <div className="v-main">
        <div className="v-top">
          <span>ShareBox credit</span>
          <span>No. 0042</span>
        </div>
        <div className="v-amount">$5.00</div>
        <dl className="v-terms">
          <dt>Lent by</dt><dd>Aman</dd>
          <dt>To</dt><dd>Riya</dd>
          <dt>Valid for</dt><dd>3 hours</dd>
          {!compact && (
            <>
              <dt>Models</dt><dd>Anthropic, any</dd>
              <dt>Limit</dt><dd>30 requests/min</dd>
            </>
          )}
        </dl>
        <div className="v-meter" aria-hidden="true"><span style={{ width: "62%" }} /></div>
        <div className="v-meter-l">
          <span>$3.10 used</span>
          <span>2 h 14 min left</span>
        </div>
      </div>
      <div className="v-stub">
        <span className="v-stub-h">Guest key</span>
        <code>sk-share-K0tN…</code>
        <span className="v-stub-n">Works only through ShareBox. Revocable any time.</span>
      </div>
    </figure>
  );
}
