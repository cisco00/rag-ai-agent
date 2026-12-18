/** Plain-language descriptions of every Business Hub section, in one place. */
export interface SectionCopy {
  id: 'health' | 'glossary' | 'segments' | 'goals' | 'decisions' | 'whatif';
  label: string;          // tab name
  question: string;       // the question this section answers, in the user's words
  what: string;           // one sentence: what it is
  example: string;        // a concrete example
  payoff: string;         // what Vela does with it
  minutes: number;
}

export const SECTIONS: SectionCopy[] = [
  {
    id: 'health', label: 'Data check',
    question: 'Can I trust my data?',
    what: 'Vela looks through your tables for gaps and problems before you rely on them.',
    example: '“12% of customer emails are missing, and the orders table has not been updated for 9 days.”',
    payoff: 'The same warnings appear under answers, so you know when a number may be unreliable.',
    minutes: 1,
  },
  {
    id: 'glossary', label: 'My terms',
    question: 'What do my business words mean?',
    what: 'Tell Vela what words like “active customer” or “revenue” mean in your company.',
    example: '“Active customer = someone who bought in the last 90 days.”',
    payoff: 'When anyone asks “how many active customers?”, Vela uses your meaning instead of guessing.',
    minutes: 2,
  },
  {
    id: 'segments', label: 'Customer groups',
    question: 'Which customers or records do I talk about often?',
    what: 'Save a group once, such as “Big spenders”, and use its name in any question.',
    example: '“Big spenders = customers who spent over 1,000.” Then ask: “How did big spenders do this month?”',
    payoff: 'Everyone gets the same group every time, with no need to re-explain it.',
    minutes: 2,
  },
  {
    id: 'goals', label: 'Goals',
    question: 'Am I on track?',
    what: 'Pick a number you care about and a target. Vela checks it every morning.',
    example: '“Revenue this month should be at least 50,000.”',
    payoff: 'You get a notification when the number starts to slip, before the month is over.',
    minutes: 3,
  },
  {
    id: 'decisions', label: 'Decision log',
    question: 'Did my decision work?',
    what: 'Write down a decision, and Vela remembers the number as it was on that day.',
    example: '“Started free shipping on 1 Dec.” Vela notes today’s order count and compares it on 15 Jan.',
    payoff: 'You see in plain words whether the change helped, hurt or made no difference.',
    minutes: 2,
  },
  {
    id: 'whatif', label: 'What if…?',
    question: 'What happens if I change something?',
    what: 'Try a change on paper before you do it in real life.',
    example: '“What happens to profit if I raise prices 5% and sales fall 3%?”',
    payoff: 'You see the likely result next to today’s numbers, with a range of outcomes.',
    minutes: 2,
  },
];

export const sectionById = (id: string) => SECTIONS.find(s => s.id === id);
