import { ink } from '@/components/ui/intents'

/** The other way to a timer: an agent sets one up for its own session, asked in its own words. Only where that can work: on a
 *  hub with timers, and of one session, where its agent has muxtower's tools. */
export const AskAgent = () => (
  <p className={ink.meta}>Ask an agent in its session: &quot;Check CI every 10 minutes until it is green.&quot;</p>
)
