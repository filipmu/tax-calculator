#!/usr/bin/env python3
"""
Quick installation test for the taxcalc package.

Run this script to verify the package is installed correctly:
    python test_installation.py
"""

import warnings


def test_installation():
    """Test that the package is installed and working."""

    print("Testing taxcalc package installation...\n")

    try:
        # Test 1: Import package
        print("✓ Test 1: Importing package...", end=" ")
        from taxcalc import (
            FilingStatus,
            Income,
            Person,
            TaxUnit,
            build_policy,
            compute_federal_income_tax,
        )
        print("PASSED")

        # Test 2: Create basic objects
        print("✓ Test 2: Creating data objects...", end=" ")
        taxpayer = TaxUnit(
            filing_status=FilingStatus.SINGLE,
            primary=Person(age=30),
            income=Income(wages_w2=100000),
        )
        print("PASSED")

        # Test 3: Run calculation
        print("✓ Test 3: Running tax calculation...", end=" ")
        policy = build_policy("federal", "income", 2024)
        with warnings.catch_warnings():
            # The example pack is deliberately non-authoritative.
            warnings.simplefilter("ignore")
            result = compute_federal_income_tax(taxpayer, policy)
        print("PASSED")

        # Test 4: Verify results
        print("✓ Test 4: Verifying results...", end=" ")
        assert result.agi == 100000, "AGI mismatch"
        assert result.taxable_income > 0, "Taxable income should be positive"
        assert result.net_tax > 0, "Tax liability should be positive"
        print("PASSED")

        print("\n" + "=" * 60)
        print("ALL TESTS PASSED!")
        print("=" * 60)
        print("\nPackage is correctly installed and working.")
        print("\nQuick calculation results:")
        print(f"  Income:         ${result.agi:>12,.2f}")
        print(f"  Taxable income: ${result.taxable_income:>12,.2f}")
        print(f"  Federal tax:    ${result.net_tax:>12,.2f}")
        print("\nNext steps:")
        print("  1. Open examples/Test policy data changes.ipynb in Jupyter Lab")
        print("  2. Run: python examples/private_law_demo.py")
        print("  3. See README.md for the full API guide")

        return True

    except ImportError as e:
        print(f"FAILED\n\nError: {e}")
        print("\nPackage not found. Try installing it:")
        print("  pip install -e .")
        return False

    except Exception as e:
        print(f"FAILED\n\nError: {e}")
        import traceback
        traceback.print_exc()
        return False


if __name__ == "__main__":
    import sys
    success = test_installation()
    sys.exit(0 if success else 1)
