import { test } from "node:test";
import assert from "node:assert/strict";
import { AbiCoder, Interface, keccak256 } from "ethers";
import { readFileSync } from "node:fs";
import { ballotKey, commitment, explainError } from "../public/logic.js";

const dao = "0x0000000000000000000000000000000000000001";
const voter = "0x0000000000000000000000000000000000000002";
const salt = "0x" + "ab".repeat(32);
const abi = new Interface(JSON.parse(readFileSync(new URL("../public/abi/DAOGovernance.json", import.meta.url))));
test("Commitment uses the same domain-separated ABI encoding as Solidity", () => {
    const expected = keccak256(AbiCoder.defaultAbiCoder().encode(
      ["uint256","address","uint256","address","bool","bytes32"],[31337,dao,1,voter,true,salt]));
    assert.equal(commitment(31337,dao,1,voter,true,salt),expected);
    assert.notEqual(commitment(11155111,dao,1,voter,true,salt),expected);
    assert.notEqual(commitment(31337,dao,1,voter,false,salt),expected);
    assert.notEqual(ballotKey(31337,dao,voter,1),ballotKey(31337,dao,dao,1));
});
test("Custom revert and user rejection become readable messages", () => {
    const data = abi.encodeErrorResult("WrongPhase",[1,0]);
    assert.match(explainError({code:"CALL_EXCEPTION",info:{error:{data}}},[abi]),/Reveal.*Commit/);
    assert.match(explainError({code:4001},[abi]),/відхилено/);
});
