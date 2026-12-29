# Notes: how the ticket drop works, in simple words

Read this before an interview. Each part says what it does and why we chose it.

**Status:** the backend code exists and passes its tests on one computer, using Amazon's own
DynamoDB Local. The website works with that code and also has a demo with sample data. Nothing has run on real
AWS yet.

## The problem

500 tickets, thousands of people, everyone clicks at the same second. Three things can go
wrong: the system falls over, the same seat is sold twice, or only the fastest networks win.

## The parts

### API Gateway: the front door
- **Does:** receives every request and limits how many get through each second.
- **Why:** a new AWS account may run only about 10 Lambda functions at once. Without a
  limit at the door, the rush would use them all.

### SQS: the waiting line for clicks
- **Does:** stores each "join" click until we have time to handle it.
- **Why:** a queue can take a sudden rush that Lambda cannot. If handling fails, the message
  is tried again. After five failures it moves to a "dead-letter queue" for a person to check.

### Lambda: the workers
- **Does:** runs our Python code only when there is work.
- **Why:** nothing to manage, and it costs nothing while idle.
- **Files:** in `src`: `api.py` (what fans and staff call), `worker.py` (reads the queues), `gate.py`
  (runs the sale).

### DynamoDB: the record of truth
- **Does:** stores fans, 500 seats, orders and tickets.
- **Why:** it can check a rule and make a change in one step. "Give me seat 12, but only if it
  is still free." If two people ask at once, one succeeds and the other is refused.
- **File:** `store.py`. Every rule that protects a seat is in this one file.

### The random draw
- **Does:** gives everyone who joined before the sale a random place in line.
- **Why:** first-come-first-served at the same second only rewards fast internet.
- **How fans can check it:** we publish a fingerprint of the secret number before the draw and
  the number itself afterwards. Anyone can repeat the draw and get the same order.
- **File:** `draw.py`.

### Step Functions: the clock
- **Does:** waits for the start time, runs the draw, then lets more fans in every 5 seconds.
- **Why:** it can wait without using a Lambda.
- **Rule:** never let in more fans than there are free seats.

### S3 status file: the live queue number
- **Does:** one small public file says "now serving 140, 360 seats left".
- **Why:** every waiting fan needs the same numbers. One file for everyone is far cheaper than
  running code for each person.

### The 5-minute hold
- **Does:** a seat is yours for 5 minutes. If you do not pay, it goes back on sale.
- **Why it is safe:** the end time is written on the seat, and we compare times when the next
  person asks. A timer also tidies up, but nothing breaks if that timer never runs.

### Missing your turn
- **Does:** you have 2 minutes to take a seat once you are let in. If you miss that, or your hold
  runs out, you can go to the back of the queue.
- **Why:** one dead phone must not block a seat, but it should not shut a fan out either.

### Test payment
- **Does:** pretends to charge. You choose "approve" or "decline". No card details exist.
- **Why:** it lets us show every path without real money.

### The website
- **Does:** shows the sale, your place, your seat, the test payment, your ticket and the staff page.
- **Why plain files:** no framework and no build step, so GitHub Pages can host it for free and you
  can explain every line. `app.js` draws the screens and `style.css` is the poster look.
- **Demo or real:** if `config.js` is empty, it uses `demo.js`, a pretend backend in the browser. If
  it holds the AWS addresses, it uses `live.js`. The screens are the same for both.
- **Waiting room:** the water rises as people are let in and reaches your flag when it is your turn.
  The page reads only the small public file while you wait, and fans far back check less often.
- **Checking the draw:** the page can repeat the draw in the fan's own browser (`draw.js`).
- **Your key:** the browser makes a secret key and sends only its fingerprint when you join. If you
  clear your browsing data, the place is lost.

### SAM template: the whole system in one file
- **Does:** `template.yaml` describes every AWS part, so AWS can build or delete it all at once.
- **Why:** repeatable, reviewable, and easy to remove so it cannot keep costing money.

### Deploy and teardown scripts
- **Does:** `aws/deploy.ps1` creates everything, `aws/sale.ps1` starts one sale, and
  `aws/teardown.ps1` deletes everything and checks that nothing is left.
- **Why:** a forgotten resource is how students get surprise bills. Deleting should be as easy as
  creating.
- **Why `aws login`:** it gives temporary access, so there is no permanent key to leak.
- **Not in the stack:** the two secret keys and the code bucket. CloudFormation cannot create an
  encrypted secret in Parameter Store, and the code must be uploaded before the stack exists.

## Words worth knowing

- **Idempotent:** doing it twice has the same effect as doing it once. A double click on Pay
  gives one ticket.
- **Transaction:** several changes that all happen or none happen. Selling the seat and
  creating the ticket is one transaction.
- **Least privilege:** each function may do only what it needs. The tidy-up function can update
  a record but cannot read the staff key.

## Honest limits

- One person can join from several browsers. A real sale needs a verified college ID.
- If the reply to a ticket scan is lost and retried, staff may see "already used" for a real
  guest. The time shown will be a second or two ago.
- After the draw, every fan asks once for their number. In a very big sale those requests are slowed
  down on purpose, so some fans see "Finding your place" for a minute or two.
