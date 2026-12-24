import type { Sample } from "./types";

const PATH = [
  ["customers", "Customers", "send orders"], ["checkout", "Checkout", "checks the order"],
  ["payments", "Payments", "books the money"], ["banks", "Banks", "move the money"], ["notifier", "Notifier", "sends the receipt"],
];

/** The way of an order through the shop, with the numbers of the last seconds. */
export function Services({ sample }: { sample?: Sample }) {
  return <section className="services">
    <h2>The shop</h2>
    <table>
      <thead><tr><th /><th>per second</th><th>failed</th><th>slowest 5%</th></tr></thead>
      <tbody>{PATH.map(([name, title, about]) => {
        const [rate, failed, slow] = sample?.services[name] ?? [null, null, null];
        const state = rate === null ? "off" : (failed ?? 0) > 5 ? "bad" : (slow ?? 0) > 1500 ? "slow" : "good";
        return <tr key={name} className={state}>
          <th scope="row">{title}<small>{about}</small></th>
          <td>{rate?.toFixed(1) ?? "–"}</td><td className="failed">{failed === null ? "–" : `${Math.round(failed)}%`}</td>
          <td className="slowest">{slow === null ? "–" : slow < 1000 ? `${slow} ms` : `${(slow / 1000).toFixed(1)} s`}</td>
        </tr>;
      })}</tbody>
    </table>
    {!!sample?.waiting && <p>{sample.waiting} receipts wait in the queue.</p>}
    {!!sample?.twice && <p className="bad">{sample.twice} orders were charged twice.</p>}
  </section>;
}
