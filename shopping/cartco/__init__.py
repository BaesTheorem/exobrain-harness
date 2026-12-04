"""cartco: used-car total cost of ownership for a low-mileage owner.

The purchase price is amortized over the car's expected remaining life, and running
costs (energy, maintenance, insurance, taxes, expected major repairs) are added per
year. Inputs live in candidates.json (sourced research parameters) and an owner file
(owner.local.json, gitignored; owner.example.json shows the fields). Local prices come
from Facebook Marketplace listings pulled by listings.py.
"""
