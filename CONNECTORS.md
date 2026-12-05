# Exporting receivables

Start with a dated invoice export. The package never calls a connector. If a separate host is authorised to fetch records, save the returned invoice records locally before running a report. Keep data from different companies in separate client folders.

## QuickBooks Online CSV

1. Open the intended company in QuickBooks Online.
2. Go to **Reports** and open **Accounts receivable ageing detail** or **Invoice List**. Choose the as-of date and include open invoices. An invoice list with paid-row and payment-date fields provides additional evidence for repeat comparisons.
3. Use **Export** to save CSV. If the interface gives you an Excel workbook, save the transaction detail sheet as CSV or use the optional XLSX reader. Remove report subtotals and keep the actual invoice rows.
4. Check that you have customer name, invoice number, issue date, due date, original amount, open balance and currency. Put the file in the company folder as `YYYY-MM-DD.csv`. Include status and paid date when available.

## Xero CSV

1. Switch to the intended organisation. Open **Business → Invoices → Awaiting Payment**.
2. Select the invoice rows and choose **Export**. For historical coverage use **Accounting → Reports → Aged Receivables Detail**, choose the report date and export the detail rows. If available, export the **Paid** tab separately for payment timing and use the single-company commands with two input files where appropriate.
3. Keep the invoice identifiers, contact names, issue and due dates, totals, open amounts and the currency. Save the weekly snapshot in the client folder. A combined export for ongoing weekly comparisons can include open and explicitly paid invoice rows in one file.
4. Keep report banners or subtotals out of the final transaction table. If the supplied dates are numeric and ambiguous, the power commands accept `--date-order dmy` or `--date-order mdy`. ISO dates work without that override.

Menu labels and available columns can vary by edition, organisation and region. Inspect the saved data before using it as the review population.

## Optional QuickBooks MCP, read-only tool registration

1. Register a QuickBooks Online app in the [Intuit developer portal](https://developer.intuit.com/). Choose the credentials for a sandbox or the production company you will use.
2. Register the callback URI. For the documented sandbox helper use `http://localhost:8000/callback` and complete browser consent for the chosen sandbox company. For production use an approved public HTTPS callback and obtain the refresh token and realm through that supported flow. The bundled sandbox helper cannot obtain new production consent.
3. Configure the [official QuickBooks MCP package](https://www.npmjs.com/package/@qboapi/qbo-mcp-server) in the host. Set `QUICKBOOKS_CLIENT_ID`, `QUICKBOOKS_CLIENT_SECRET`, `QUICKBOOKS_REFRESH_TOKEN` and `QUICKBOOKS_REALM_ID` from the authorised app and company. Set `QUICKBOOKS_ENVIRONMENT` to `sandbox` or `production` to match the credentials. Store credentials separately from invoices, state and reports.
4. Set **all three** of these host settings to the literal value `true`. Then inspect the tool list to confirm only reads are exposed.

| Setting | Mutations hidden |
| --- | --- |
| `QUICKBOOKS_DISABLE_WRITE` | Create |
| `QUICKBOOKS_DISABLE_UPDATE` | Update |
| `QUICKBOOKS_DISABLE_DELETE` | Delete or void |

These switches restrict the registered tools. The provider's Accounting OAuth permission and local refresh-token storage still apply. Export the raw invoice response with open amounts and customer identifiers. Do not rely on formatted summaries for a row-level tie-out.

## Optional Xero MCP, read-only scopes

1. Choose one Xero organisation and authorise an app with appropriate read scopes. Prefer a host-managed OAuth bearer token for read-only access. Follow the [scope documentation](https://developer.xero.com/documentation/guides/oauth2/scopes/) for the app type and grant used in your organisation.
2. For invoice and contact reads, request `accounting.invoices.read` and `accounting.contacts.read` where the app supports granular scopes. Add `accounting.payments.read` for payment history and `accounting.reports.aged.read` only if your appointment requires aged reports. Use any applicable legacy read scope only as directed by Xero's scope documentation. Avoid write scopes.
3. Configure the [official Xero MCP package](https://www.npmjs.com/package/@xeroapi/xero-mcp-server) in your host. Supply the authorised access token as `XERO_CLIENT_BEARER_TOKEN`. For a [Custom Connection](https://developer.xero.com/documentation/guides/oauth2/custom-connections/) that supports the chosen scopes, use `XERO_CLIENT_ID`, `XERO_CLIENT_SECRET` and an explicit space-separated `XERO_SCOPES` list. Default scopes can include writes. Verify the effective granted scopes before use.
4. Confirm which organisation the tool selected. The server selects the first connection returned for its token. It can advertise write tools even with read-only scopes. Only call read tools and keep API enforcement in place.
5. Page through the invoice reads and keep **ACCREC** sales invoices for this workflow. Bills are **ACCPAY**. Save the full records as CSV or JSON with contact, invoice number, dates, currency and open amount. Payment records can support separate review; their existence does not update the local invoice snapshot.

A local assistant may be attached to a remote model. Keep unapproved client records out of any host/provider that is not authorised to process them.
