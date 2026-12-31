# plan-watch/data

Gitignored. `state.json` holds the last judged message id of each conversation and the notices already sent. If it is missing, the next run judges the messages of the last 3 days again; entries that exist are not duplicated. `last-alert` holds the date of the last failure alert.
