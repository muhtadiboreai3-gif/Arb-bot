import unittest
from urllib.parse import parse_qs, urlparse

from wallet_links import bitget_wallet_pancakeswap_url, is_pancakeswap_pool


class PancakeSwapWalletLinkTests(unittest.TestCase):
    def setUp(self):
        self.token = "0x" + "a" * 40
        self.stable = "0x" + "b" * 40
        self.config = {"stable_address": self.stable}

    def test_detects_pancakeswap_dex_identifier(self):
        self.assertTrue(is_pancakeswap_pool({"dex": "pancakeswap-v3"}))
        self.assertTrue(is_pancakeswap_pool({"dexId": "PancakeSwap"}))
        self.assertFalse(is_pancakeswap_pool({"dex": "uniswap"}))

    def test_builds_bitget_wallet_bsc_deeplink_for_manual_buy_review(self):
        pool = {"dex": "pancakeswap", "addr": self.token}
        link = bitget_wallet_pancakeswap_url("bsc", pool, "dex2cex", self.config)
        outer = parse_qs(urlparse(link).query)
        self.assertEqual(outer["action"], ["dapp"])
        inner = parse_qs(urlparse(outer["url"][0]).query)
        self.assertEqual(inner["chain"], ["bsc"])
        self.assertEqual(inner["inputCurrency"], [self.stable])
        self.assertEqual(inner["outputCurrency"], [self.token])
        self.assertEqual(outer["_needChain"], ["bnb"])

    def test_sell_direction_reverses_pair_and_unsupported_chain_returns_empty(self):
        pool = {"dex": "pancakeswap-v3", "addr": self.token}
        link = bitget_wallet_pancakeswap_url("bsc", pool, "cex2dex", self.config)
        inner = parse_qs(urlparse(parse_qs(urlparse(link).query)["url"][0]).query)
        self.assertEqual(inner["inputCurrency"], [self.token])
        self.assertEqual(inner["outputCurrency"], [self.stable])
        self.assertEqual(bitget_wallet_pancakeswap_url("solana", pool, "dex2cex", self.config), "")

    def test_no_link_for_non_pancakeswap_pool_or_missing_contract(self):
        self.assertEqual(bitget_wallet_pancakeswap_url("bsc", {"dex": "uniswap", "addr": self.token}, "dex2cex", self.config), "")
        self.assertEqual(bitget_wallet_pancakeswap_url("bsc", {"dex": "pancakeswap"}, "dex2cex", self.config), "")


if __name__ == "__main__":
    unittest.main()
