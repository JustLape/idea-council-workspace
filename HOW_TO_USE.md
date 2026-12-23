# How to use the Idea Council (simple version)

## What it is

You write down an idea. A few different AIs read it and pick it apart: one looks for holes, one thinks like your customer, one like an engineer, one counts the money, and one defends you. After each round, a chairman AI writes a better version of your plan, and they start again on that. At the end you get a verdict and an answer to each of your questions.

It is good at finding questions you had not thought of. It cannot look anything up on the internet, so the facts are your job: put the ones you know into your text, and check the ones it claims.

## Turn it on

1. Open the folder `Desktop\Projects\idea-council-workspace\idea-council`.
2. Double-click `start.bat`. A black window opens. A few seconds later the page opens in your browser.
3. Leave the black window open. It is the engine.

No page? Type `http://127.0.0.1:5173` into your browser.

## Play with it first (free, less than a minute)

1. Click **Use the sample idea**.
2. Tick **Demo mode**.
3. Click **Convene the council**.

The answers are fake, but you see what everything looks like. Nothing can break.

## Ask about your own idea

1. Click **+ New idea** and write your idea into the big box.
2. Pick a council from the list:

   | Council | Cost | When |
   |---|---|---|
   | **Full council** | free | To try things out. It is slow, because free AIs are often busy: on one evening the first round took more than half an hour. Then two AIs play several roles, and the opinions are less independent |
   | **Lean council** | free | Smaller: four AIs and fewer calls |
   | **Audited council** | real money: $0.69 to $0.93 a run so far, never more than $1 | Ideas that matter to you. Better AIs, takes 30 to 45 minutes |

   Leave the other two alone: *Mixed* needs an extra program, and *Paid budget* is the older paid one.
3. Pick a mode. **Auto** runs to the end by itself. **Step** stops after every round, asks you questions and lets you accept or reject the new plan.
4. Click **Convene the council**. A paid council shows you the price and asks once more before it spends anything.

You can close the page while it works, but not the black window.

### What to write

One sentence works, but a better text gets a better answer. Write down:

- **The idea**, in two or three sentences.
- **Who does it and with what:** money, hours a week, what you can and can't do.
- **The goal**, with a number: "€300 a month", "100 users".
- **What you know for sure:** prices, rules, things you already tried.
- **Your questions:** "Should I try this?", "What is the cheapest way to test it?" The chairman answers each one.

Leave out names, addresses and passwords. The text goes to other companies' AIs, and the free ones may keep it.

## What happens while it runs

1. The chairman rewrites your idea in neutral words, so that nobody flatters you.
2. Each AI writes down what is wrong with it.
3. They grade each other's points without knowing who wrote them.
4. The most serious points get a second look: one AI argues against the point, another one rules on it.
5. The chairman gives a verdict, answers your questions and writes a better plan. Then the next round starts.

It stops when nothing new and serious turns up, or after 6 rounds (4 for the Lean council).

## Read the result

Click the **Overview** tab. At the top is the verdict on your own idea, then the one on the council's improved version, then the answers to your questions and the improved plan.

| Word | Meaning |
|---|---|
| **PURSUE** | Do it, with normal fixes on the way |
| **PIVOT** | Do it only after changing something important |
| **KILL** | Don't do it like this |
| **confirmed** | The council thinks this really breaks the plan |
| **unresolved** | Nobody could show it. You have to find out |
| **suggestion** | An idea, not a mistake |
| **refuted** | The criticism was wrong |

Don't believe "confirmed" blindly. When we checked eleven of them by hand, only four were right. Read the reason and decide yourself.

Look up every law, tax rule and price before you act on it. In one run the council "confirmed" a tax rule that was wrong and built its final plan on it.

**Export Markdown** saves the whole report as a file.

## Turn it off

- **Stop** ends a run that is going. **Resume (+2 rounds)** carries on with it later.
- To turn everything off, close the black window.

## If something looks wrong

| You see | What it means |
|---|---|
| "429", "busy", "backup used" | A free AI is overloaded. The app waits or takes another one. Too many of these? Try again later |
| **Budget stop** | A limit is reached; the text next to it says which. Free calls for today: click **Resume** tomorrow. The limit of this one run: start a new one |
| **Interrupted** | The black window was closed during a run. Start it again and click **Resume** |
| "Cannot reach the backend", or no page at all | The black window is closed. Double-click `start.bat` |

More detail is in [README_IDEA_COUNCIL.md](README_IDEA_COUNCIL.md).
