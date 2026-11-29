package vault

import (
	"errors"
	"time"
)

// Status constants
const (
	StatusIssued   = "ISSUED"
	StatusAccepted = "ACCEPTED"
	StatusPaid     = "PAID"
	StatusVoided   = "VOIDED"
	StatusDisputed = "DISPUTED"
)

// InvoiceEntry records a single invoice registration and settlement agreement.
type InvoiceEntry struct {
	Fingerprint  string `json:"fingerprint"`
	Submitter    string `json:"submitter"`
	Recipient    string `json:"recipient,omitempty"`
	AmountUgnot  int64  `json:"amount_ugnot"`
	DueDate      int64  `json:"due_date"`
	DocumentName string `json:"document_name"`
	Status       string `json:"status"`
	Timestamp    int64  `json:"timestamp"`
	AcceptedAt   int64  `json:"accepted_at,omitempty"`
	PaidAt       int64  `json:"paid_at,omitempty"`
}

// Realm is the Go struct representation of the invoice fingerprint realm.
type Realm struct {
	entries      map[string]InvoiceEntry
	bySubmitter  map[string][]string
	byRecipient  map[string][]string
	count        int64
	totalSettled int64
}

// NewRealm creates a new empty vault realm.
func NewRealm() *Realm {
	return &Realm{
		entries:     make(map[string]InvoiceEntry),
		bySubmitter: make(map[string][]string),
		byRecipient: make(map[string][]string),
		count:       0,
	}
}

// RegisterInvoice stores a new fingerprint on the realm (backward-compatible).
func (r *Realm) RegisterInvoice(fingerprint, submitter, docName string) (int64, error) {
	return r.IssueInvoice(fingerprint, submitter, docName, "", 0, 0)
}

// IssueInvoice stores a new invoice with designated recipient and amount.
func (r *Realm) IssueInvoice(fingerprint, submitter, docName, recipient string, amountUgnot, dueDate int64) (int64, error) {
	if len(fingerprint) != 64 || !isHex(fingerprint) {
		return 0, errors.New("fingerprint must be 64 hex characters")
	}
	if submitter == "" {
		return 0, errors.New("submitter address is required")
	}
	if _, exists := r.entries[fingerprint]; exists {
		return 0, errors.New("fingerprint already registered")
	}

	ts := time.Now().Unix()
	entry := InvoiceEntry{
		Fingerprint:  fingerprint,
		Submitter:    submitter,
		Recipient:    recipient,
		AmountUgnot:  amountUgnot,
		DueDate:      dueDate,
		DocumentName: docName,
		Status:       StatusIssued,
		Timestamp:    ts,
	}

	r.entries[fingerprint] = entry
	r.bySubmitter[submitter] = append(r.bySubmitter[submitter], fingerprint)
	if recipient != "" {
		r.byRecipient[recipient] = append(r.byRecipient[recipient], fingerprint)
	}
	r.count++

	return ts, nil
}

// AcceptInvoice marks the invoice as accepted by recipient.
func (r *Realm) AcceptInvoice(fingerprint, caller string) error {
	entry, ok := r.entries[fingerprint]
	if !ok {
		return errors.New("invoice not found")
	}
	if entry.Recipient != "" && entry.Recipient != caller {
		return errors.New("only designated recipient can accept invoice")
	}
	if entry.Status != StatusIssued {
		return errors.New("invoice cannot be accepted in current status")
	}

	entry.Status = StatusAccepted
	entry.AcceptedAt = time.Now().Unix()
	r.entries[fingerprint] = entry
	return nil
}

// PayInvoice settles an invoice.
func (r *Realm) PayInvoice(fingerprint, caller string) error {
	entry, ok := r.entries[fingerprint]
	if !ok {
		return errors.New("invoice not found")
	}
	if entry.Recipient != "" && entry.Recipient != caller {
		return errors.New("only designated recipient can pay invoice")
	}
	if entry.Status == StatusPaid {
		return errors.New("invoice already paid")
	}

	entry.Status = StatusPaid
	entry.PaidAt = time.Now().Unix()
	r.entries[fingerprint] = entry
	r.totalSettled += entry.AmountUgnot
	return nil
}

// GetEntry returns the InvoiceEntry for a given fingerprint.
func (r *Realm) GetEntry(fingerprint string) (InvoiceEntry, error) {
	if len(fingerprint) != 64 || !isHex(fingerprint) {
		return InvoiceEntry{}, errors.New("invalid fingerprint format")
	}
	entry, ok := r.entries[fingerprint]
	if !ok {
		return InvoiceEntry{}, errors.New("fingerprint not registered")
	}
	return entry, nil
}

// GetEntriesBySubmitter returns all fingerprints registered by a given submitter.
func (r *Realm) GetEntriesBySubmitter(submitter string) ([]InvoiceEntry, error) {
	if submitter == "" {
		return nil, errors.New("submitter address is required")
	}
	fps, ok := r.bySubmitter[submitter]
	if !ok {
		return []InvoiceEntry{}, nil
	}
	entries := make([]InvoiceEntry, 0, len(fps))
	for _, fp := range fps {
		if entry, ok := r.entries[fp]; ok {
			entries = append(entries, entry)
		}
	}
	return entries, nil
}

// Count returns the total number of registered fingerprints.
func (r *Realm) Count() int64 {
	return r.count
}

// TotalSettled returns the cumulative ugnot volume settled.
func (r *Realm) TotalSettled() int64 {
	return r.totalSettled
}

func isHex(s string) bool {
	for i := 0; i < len(s); i++ {
		c := s[i]
		if !((c >= '0' && c <= '9') ||
			(c >= 'a' && c <= 'f') ||
			(c >= 'A' && c <= 'F')) {
			return false
		}
	}
	return true
}
