package vault

import (
	"testing"
)

func TestRegisterInvoice(t *testing.T) {
	r := NewRealm()
	fp := "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
	submitter := "g1jg8mtutu9khhfwc4nxmuhcpftf0pajdhfvsqf5"
	docName := "sample-invoice.pdf"

	ts, err := r.RegisterInvoice(fp, submitter, docName)
	if err != nil {
		t.Fatalf("unexpected error registering invoice: %v", err)
	}
	if ts <= 0 {
		t.Fatalf("expected positive timestamp, got %d", ts)
	}
	if r.Count() != 1 {
		t.Fatalf("expected count 1, got %d", r.Count())
	}

	entry, err := r.GetEntry(fp)
	if err != nil {
		t.Fatalf("unexpected error getting entry: %v", err)
	}
	if entry.Fingerprint != fp || entry.Submitter != submitter || entry.DocumentName != docName {
		t.Fatalf("entry mismatch: %+v", entry)
	}

	// Duplicate registration should fail
	_, err = r.RegisterInvoice(fp, submitter, docName)
	if err == nil {
		t.Fatalf("expected error on duplicate registration, got nil")
	}
}

func TestBilateralLifecycle(t *testing.T) {
	r := NewRealm()
	fp := "1111111111111111111111111111111111111111111111111111111111111111"
	issuer := "g1ryq6ldrlwtsvp0mhs5r8g7qflp2upe4lw57zk2"
	client := "g1jg8mtutu9khhfwc4nxmuhcpftf0pajdhfvsqf5"
	docName := "consulting-agreement.pdf"
	amount := int64(10000000) // 10 GNOT

	_, err := r.IssueInvoice(fp, issuer, docName, client, amount, 1800000000)
	if err != nil {
		t.Fatalf("unexpected issue error: %v", err)
	}

	entry, _ := r.GetEntry(fp)
	if entry.Status != StatusIssued {
		t.Fatalf("expected ISSUED status, got %s", entry.Status)
	}

	// Client accepts
	err = r.AcceptInvoice(fp, client)
	if err != nil {
		t.Fatalf("unexpected accept error: %v", err)
	}
	entry, _ = r.GetEntry(fp)
	if entry.Status != StatusAccepted {
		t.Fatalf("expected ACCEPTED status, got %s", entry.Status)
	}

	// Client pays
	err = r.PayInvoice(fp, client)
	if err != nil {
		t.Fatalf("unexpected pay error: %v", err)
	}
	entry, _ = r.GetEntry(fp)
	if entry.Status != StatusPaid {
		t.Fatalf("expected PAID status, got %s", entry.Status)
	}
	if r.TotalSettled() != amount {
		t.Fatalf("expected total settled %d, got %d", amount, r.TotalSettled())
	}
}
